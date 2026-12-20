# 一加 9（SM8350）Gunyah EL2 `vgic_redeliver_lr` 断言导致 900E 宕机排查与解决方案

本文记录一加 9 标准版（LE2110，`lemonade`，SM8350 / Lahaina）运行主线 Linux 6.7 期间，在长时间低负载或空闲窗口突发硬复位并进入 Qualcomm HS-USB Diagnostics 900E（XBL RamDump）的根因定位与固化方案，供后续内核构建与维护直接参考。

## 1. 现象与关键证据

- **表现**：系统在无 Linux 内核 oops/panic、无 OOM、无 USB 断电的情况下突然硬复位，USB 断开并枚举为 `VID_05C6&PID_900E`；重启后 `ramoops` 无崩溃栈。典型触发时机为连续稳定运行数十小时至十余天后的夜间低负载/空闲期。
- **Sahara 内存转储直接证据**：
  - 在 `CD_BTIMM.BIN` 的 Gunyah EL2 Hypervisor 日志中捕获到致命断言：
    ```text
    Hypervisor cold boot, version: haven-35898553a prod (Wed Oct 4 10:26:07 2023 UTC)
    ...
    Assert failed in vgic_redeliver_lr at hyp/vm/vgic/src/deliver.c:684: !is_hw && !ICH_LR_EL2_base_get_HW(&status->lr.base)
    hyp_dump: error registering dump table.
    Making SMC call TZ_SECURE_WDOG_TRIGGER_ID
    ```
  - 随后 TrustZone（EL3，`OCIMEM.BIN`）收到安全看门狗触发（`700124`/`700125`），依次关闭子系统进入 SDI（`Debug reset main enter` → `-DEAD END-`），最终落入 900E RamDump。
  - `PMIC_PON` 原始字节为 `8510401080004000`，`RST_STAT` 为 `03000000`（与早期原版内核运行 15.44 天后夜间进 900E 的硬件复位记录一致，说明并非无屏渲染、蓝牙或 NCM 等新补丁引入）。
  - 另对照早期一次音频调试引发的硬复位，其 `CD_BTIMM.BIN` 无 Gunyah 断言，属独立的 DISPCC `GEM_NOC` 总线异常（已由 `dispcc_sm8250.op9_skip_dsi=1` 规避）。

## 2. 根因机理（Gunyah EL2 与 SM8350 深层 PSCI `cpuidle` 竞态）

对转储中的 Gunyah 连续内存镜像（`CD_STRCT + CD_BTDDR + CD_BTIMM + CD_SHIMM`）与设备树、内核 `cpuidle-psci` 源码交叉分析，完整触发链路如下：

1. **崩溃瞬间 7/8 核心处于深层 PSCI 休眠**
   - 从 `hyp_debug_info` 定位到的 Gunyah 全局 CPU 电源状态数组在崩溃瞬间为 `[2, 2, 2, 2, 2, 2, 2, 4]`（`2` = 进入 PSCI suspend 断电休眠，`4` = 在线运行），即 **CPU0..CPU6 全部深睡，仅 CPU7 唯一在线**。
2. **`vgic_redeliver_lr` 断言条件**
   - `deliver.c:684` 仅在以下条件同时满足时触发：Gunyah 以 `is_hw = 1`（硬件转发 SPI，`VIRQ_TRIGGER_VGIC_FORWARDED_SPI`）重投递中断，而目标 vCPU 对应的 List Register（`ICH_LR<n>_EL2`）仍处于 `HW = 1` 且 `State = PENDING (1)`（或 `3`）。
   - Gunyah 中仅有两处路径会携带 `is_hw = 1` 调用 `vgic_deliver` → `vgic_redeliver_lr`：
     - `vgic_change_irq_enable`（EL1 写 `GICD_ISENABLER` 重新使能转发 SPI）；
     - `virq_assert`（物理 GIC 重新上报转发 SPI）。
3. **Linux / DTB 侧触发放大器**
   - `sm8350.dtsi` 默认启用 PSCI **OSI 模式**、`state1`（`cpu-sleep-0-0` / `cpu-sleep-1-0`，`0x40000004`，声明了 `local-timer-stop`）以及集群掉电（`cluster-sleep-0` / `cluster-sleep-1`，`0x41000044` / `0x4100c344`）。
   - 实机观察仅开机 25 分钟，`state1` 就进入约 132 万次、被拒绝约 9.55 万次。
   - 由于 `state1` 带有 `local-timer-stop`，核心进入深睡时本地 `arch_timer`（PPI 27）停止，内核退回使用 **`arch_mem_timer`（GICv3 SPI 38）** 做跨核 tick 广播。`/proc/interrupts` 确认 **SPI 38 是全系统唯一在 CPU0..CPU7 之间持续高频迁移和开关的硬件 SPI**（其余外设 SPI 均固定在单核）。
   - 当系统进入深度空闲（多数核心进入 PSCI 掉电/集群休眠）且转发 SPI 在休眠/唤醒核的 LR 同步窗口内被再次使能或重上报时，便会命中签名 OEM Gunyah 固件中的该断言。

## 3. 解决方案

由于 Gunyah EL2 为高通签名固件不可修改，需从 Linux 侧切断深层 PSCI 掉电及 `local-timer-stop` 触发路径，仅保留架构级 `WFI`（`state0`）。核对 Linux 6.7 源码（`drivers/cpuidle/cpuidle-psci.c`、`drivers/cpuidle/dt_idle_states.c`、`drivers/base/power/domain.c`）确认：

- `state1` 是单核 PSCI 掉电、OSI 集群掉电与 `local-timer-stop` 的唯一入口；
- 禁用上述四个深睡节点后，`dt_idle_states` 与 `of_genpd_parse_idle_states` 均通过 `of_device_is_available()` 干净跳过，内核自动回退到默认架构 `cpu_do_idle()`（纯 ARM `WFI`），不再发起 `PSCI CPU_SUSPEND`，也不再触发 `arch_mem_timer`（SPI 38）跨核广播。

### 方案一：新构建默认固化（推荐，已合入本仓库）

`arch/arm64/boot/dts/qcom/sm8350-oneplus-lemonade.dts` 已默认禁用以下 4 个深睡状态节点：

```dts
&LITTLE_CPU_SLEEP_0 {
	status = "disabled";
};

&BIG_CPU_SLEEP_0 {
	status = "disabled";
};

&CLUSTER_SLEEP_APSS_OFF {
	status = "disabled";
};

&CLUSTER_SLEEP_AOSS_SLEEP {
	status = "disabled";
};
```

后续只要基于本仓库的 `sm8350-oneplus-lemonade.dts` 构建并打包 DTB，即从内核启动第 0 秒生效，无需额外手动配置。

### 方案二：沿用旧 DTB 时的启动参数兜底

如果打包镜像时复用了手机既有分区中未更新的旧 DTB，可在内核 `cmdline` 中追加：

```text
cpuidle.off=1
```

该参数同样会使内核回退到默认架构 `WFI`，不会进入 PSCI 深睡。

### 方案三：已运行系统的免重启热修与开机脚本

对于当前已运行且暂不重启的机器，可直接安装本目录提供的 OpenRC 启动脚本 `op9-disable-deep-cpuidle.start`：

```sh
sudo install -m 0755 -o root -g root tools/usb/oneplus9/op9-disable-deep-cpuidle.start /etc/local.d/op9-disable-deep-cpuidle.start
sudo /etc/local.d/op9-disable-deep-cpuidle.start
```

确保 OpenRC `local` 服务已加入 `default` 运行级。如需回退，删除 `/etc/local.d/op9-disable-deep-cpuidle.start` 并将 `/sys/devices/system/cpu/cpu[0-7]/cpuidle/state1/disable` 写回 `0` 即可，无需重启。

## 4. 实机验证与功耗/温度观测

在一加 9（LE2110，插电常开无屏模式）上执行方案三后的前后对比：

| 观测项 | 禁用前（10 秒基线） | 禁用后（30 秒连续采样） |
| --- | --- | --- |
| `cpuidle/state1`（`cpu-sleep-*`）进入次数 | +8,277 次 / 10 秒 | **+0 次 / 30 秒**（8 核均 `disable=1`） |
| `cpuidle/state0`（`WFI`）进入次数 | 正常增长 | 正常增长（+133,560 次 / 30 秒） |
| `arch_mem_timer`（GICv3 SPI 38）中断计数 | 跨 8 核约 +1,700 次 / 10 秒 | **8 核全部 +0 次 / 30 秒** |
| PMIC 温度（`pm8350*`） | `37.0 °C` | `37.0 °C` |
| 电池温度（`bq27541-0`） | `30.6 °C` | `30.7 °C`（+0.1 °C） |
| USB 输入功率 | 3.26–4.82 W（均值 4.15 W） | 2.66–4.19 W（均值 3.41 W） |

### 验证命令

```sh
# 1. 确认 state1 已禁用（或使用新 DTB / cpuidle.off=1 时不再存在 state1）
grep . /sys/devices/system/cpu/cpu[0-7]/cpuidle/state*/disable 2>/dev/null || echo "cpuidle deep states absent (WFI fallback)"

# 2. 隔 10 秒复查 arch_mem_timer (SPI 38) 不再增长
grep arch_mem_timer /proc/interrupts; sleep 10; grep arch_mem_timer /proc/interrupts
```
