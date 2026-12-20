# 一加 9（LE2110）主线 Linux 内核适配

这份 Linux 内核源码基于 Linux 6.7 与 postmarketOS 的 SM8350 分支，面向运行 postmarketOS 的一加 9 标准版（LE2110，`lemonade`），在启用 USB 3.0 外设模式的基础上，补充了无屏运行、Adreno 660 无头渲染、蓝牙初始化、I/O 记账以及深层 PSCI 休眠 900E 宕机规避等已实机验证的修复。

[USB 3.0 构建、安装与测试记录](../tools/usb/oneplus9/README.md) · [Gunyah 900E 宕机排查与规避](../tools/usb/oneplus9/DEBUG-GUNYAH-VGIC-900E.md) · [USB 3.0 设备树改动](../arch/arm64/boot/dts/qcom/sm8350-oneplus-lemonade-usb3.dtsi) · [USB 3.0 内核配置片段](../arch/arm64/configs/lemonade-usb3.config) · [I/O 记账内核配置片段](../arch/arm64/configs/lemonade-io.config)

## 新增改动一览

除原有的 USB 3.0 外设模式（5 Gb/s SuperSpeed NCM/ACM 及断线恢复）外，`main` 分支还包含以下 6 组已在一加 9 真机验证的内核补丁与配置：

1. **无屏 DSI 时钟过滤（`dispcc_sm8250`）**
   - 改动文件：`drivers/clk/qcom/dispcc-sm8250.c`
   - 启动参数：`dispcc_sm8250.op9_skip_dsi=1`（默认关闭）
   - 在无屏运行且无显示消费者绑定时跳过未使用的 DSI byte/pixel 时钟，避免 DISPCC 运行时挂起期间触发无父时钟报错；启用原生 DSI 屏幕时保持默认关闭即可。
2. **USB NCM 防丢包修复（上游回溯）**
   - 改动文件：`drivers/usb/gadget/function/f_ncm.c`（上游提交 `76c51146820c`）
   - 修复 Windows 主机在 NTB 末尾额外补 1 字节时导致整批已解析 NCM 数据包被误丢弃的问题。
3. **I/O 记账内核配置片段**
   - 新增文件：`arch/arm64/configs/lemonade-io.config`
   - 可选开启 `CONFIG_TASKSTATS`、`CONFIG_TASK_XACCT`、`CONFIG_TASK_IO_ACCOUNTING` 与 `CONFIG_BLK_DEV_THROTTLING`，用于按进程观测与限制磁盘 I/O。
4. **Adreno 660 无头渲染与 GPU 节点启用**
   - 改动文件：`drivers/gpu/drm/msm/msm_drv.c`、`drivers/gpu/drm/msm/msm_gpu.c`、`drivers/gpu/drm/msm/adreno/`、`arch/arm64/boot/dts/qcom/sm8350-oneplus-lemonade.dts`
   - 启动参数：`msm.op9_render_only=1`（默认关闭）
   - 在设备树中启用 `lemonade` 的 `&gpu`（`gpu@3d00000`）节点，支持在不依赖 MDSS 显示管线的情况下初始化 Adreno 660 渲染节点，并补齐 Adreno 与 GMU 初始化错误路径的资源回滚与释放。
5. **GENI 串口与 QCA6490 蓝牙初始化修复**
   - 改动文件：`drivers/tty/serial/qcom_geni_serial.c`、`drivers/bluetooth/hci_qca.c`、`drivers/bluetooth/btqca.c`
   - 修复 GENI UART 收到空包 RX DMA 完成中断后未重新装填缓冲区导致串口停滞的问题；为 QCA6490 补齐波特率切换前后的 UART 流控、下电 100 ms 复位延时，并恢复标准的 10 秒初始化超时。
6. **禁用深层 PSCI CPU/集群休眠（规避 Gunyah EL2 900E 宕机）**
   - 改动文件：`arch/arm64/boot/dts/qcom/sm8350-oneplus-lemonade.dts`、`tools/usb/oneplus9/DEBUG-GUNYAH-VGIC-900E.md`、`tools/usb/oneplus9/op9-disable-deep-cpuidle.start`
   - 在 `lemonade` 设备树中禁用 `LITTLE_CPU_SLEEP_0`、`BIG_CPU_SLEEP_0`、`CLUSTER_SLEEP_APSS_OFF`、`CLUSTER_SLEEP_AOSS_SLEEP`，仅保留架构级 `WFI`，根断 OEM Gunyah EL2（`haven-35898553a prod`）在深睡及 `arch_mem_timer`（SPI 38）跨核广播下触发 `vgic_redeliver_lr` 断言进入 900E 的竞态；详见[排查与规避文档](../tools/usb/oneplus9/DEBUG-GUNYAH-VGIC-900E.md)。

### 无头模式推荐内核启动参数

若将一加 9 作为无屏 Linux 主机使用并启用 Adreno 660 无头渲染，可在启动参数中追加：

```text
dispcc_sm8250.op9_skip_dsi=1 msm.op9_render_only=1
```

若设备仍连接原生 DSI 屏幕，请不要添加上述两个参数。若打包镜像时仍沿用旧版 DTB（未包含本仓库的深睡禁用改动），建议额外追加 `cpuidle.off=1` 或部署 `tools/usb/oneplus9/op9-disable-deep-cpuidle.start`。

## USB 3.0 外设模式

手机通过同一根线提供 USB 网卡（NCM）和串口（ACM）。接入 USB 3 端口时可以协商到 **5 Gb/s**，接入 USB 2 端口时可以回落到 **480 Mb/s**。

### 适用范围

只在 LE2110、postmarketOS v26.06 和 Windows 主机的组合上做过下列测试。控制器固定为外设模式。这里的结论不涵盖一加 9 Pro、USB 主机模式或其他系统。

仓库提供源码和工具。要制作试用镜像，还需要本机的内核配置、启动镜像和设备树。请先备份并确认能恢复原系统。**不要上传从手机读出的镜像或重打包后的镜像**，其中可能保留设备配置和启动脚本。

## 实测表现

下表摘自 [LE2110 测试记录](../tools/usb/oneplus9/README.md#le2110-实测数据)。速率为单路 TCP 有效载荷，每个方向测三次，取中位数。

| 场景 | USB 协商速率 | 手机发往电脑 | 电脑发往手机 |
| --- | --- | ---: | ---: |
| 主机后置端口，Type-C 插头反向 | 5 Gb/s | 311.56 MB/s | 144.82 MB/s |
| 保持接线，Windows 重启后自动恢复 | 5 Gb/s | 309.98 MB/s | 145.79 MB/s |
| 换到独立 USB 2 集线器后自动恢复 | 480 Mb/s | 26.72 MB/s | 38.56 MB/s |

切换端口或重启主机时，若枚举停滞，手机上的 OpenRC 服务会先尝试用 USB 2 恢复连接，再重新开放两种速率。NetworkManager 补丁让普通的网络上下线事件保留网卡和串口绑定。

## 运行回归测试

在仓库根目录执行下面的命令。测试用模拟状态检查重试间隔、挂起、主机复位和重新枚举，无需接入手机。实际吞吐和插头正反向仍需用真机验证。

```sh
python3 -B -m unittest discover -s tools/usb/oneplus9 -p test_usb_link.py
```

## 源码与许可

`pmos-v26.06` 保留 Linux v6.7 快照及后续 138 个[上游提交](https://gitlab.com/sm8350-mainline/linux/-/tree/ffb1b0db511df03829fa0c9682f2412c0db7f717)。`main` 在此基础上加入 LE2110 适配。这是实验性内核分支，不保证持续提供安全更新。

Linux 内核沿用 [GPLv2（仅限第 2 版，附系统调用例外）](../COPYING)，LE2110 设备树沿用 BSD-3-Clause。独立用户空间脚本和可选的 USB 功率采集补丁采用 [GPLv3（仅限第 3 版）](../tools/usb/oneplus9/COPYING.GPL-3.0)。NetworkManager 调度脚本补丁保留 GPLv3 或更高版本。

详见[各组件许可](../tools/usb/oneplus9/README.md#补丁来源与许可)和[功率采集补丁声明](../tools/usb/oneplus9/README.md#功率采集补丁声明)。
