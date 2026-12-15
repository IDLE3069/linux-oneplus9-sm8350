# 一加 9 的 USB SuperSpeed 适配

这套改动针对一加 9 标准版（LE2110，`lemonade`）。[设备树片段](../../../arch/arm64/boot/dts/qcom/sm8350-oneplus-lemonade-usb3.dtsi)把 SM8350 的组合 PHY 接到第一路 DWC3 控制器和 PMIC GLINK 管理的 Type-C 接口。DWC3 固定工作在外设模式。启动早期创建的 USB 网卡（NCM）和串口（ACM）共用一条链路，主机可以协商 SuperSpeed 或 High Speed。

`pmos-v26.06` 从 Linux v6.7 的源码快照开始，包含其后 138 个下游提交，截至 [SM8350 上游的 `ffb1b0db511df03829fa0c9682f2412c0db7f717`](https://gitlab.com/sm8350-mainline/linux/-/tree/ffb1b0db511df03829fa0c9682f2412c0db7f717)。由于省略了 v6.7 之前的历史，导入后的提交 ID 与原仓库不同。每条导入记录末尾的 `Upstream-Commit` 保留了原始 ID。基线的 Git 树对象为 `6551022fdb828611b5e91c54987dc9e9f946261e`。

> **准备试用前**，请备份启动镜像并确认可以恢复原系统。下面的示例基于 LE2110 的 A 槽和 postmarketOS v26.06。设备型号、槽位或输入文件不符时，请先核对差异。建议把本机配置、固件、启动镜像和构建产物放在仓库外。

## 构建内核和设备树

在 AArch64 上使用 Bash。测试所用的 postmarketOS 构建环境为 Alpine GCC 15.2.0 和 binutils 2.45.1。请把源码导出到 Git 工作树之外，避免 `CONFIG_LOCALVERSION_AUTO` 追加 Git 版本后缀。重打包工具要求内核版本为 `6.7.0`。

先设置三个绝对路径，后续构建命令在同一个 Bash 会话里运行。

| 变量 | 目录内容 |
| --- | --- |
| `src` | 导出的完整内核源码，包含 `tools/usb/oneplus9` |
| `out` | 单独的构建输出目录 |
| `inputs` | 本机的 `kernel-active.config`。制作试用镜像时还需 `boot_a-original.img` 和从中取出的 `lemonade-original.dtb` |

```bash
mkdir -p "$out/empty-user-sysroot"
"$src/scripts/kconfig/merge_config.sh" -m -O "$out" "$inputs/kernel-active.config" \
    "$src/arch/arm64/configs/lemonade-usb3.config"
km=(make -C "$src" O="$out" ARCH=arm64 CC=aarch64-alpine-linux-musl-gcc HOSTCC=gcc
    USERCFLAGS="--sysroot=$out/empty-user-sysroot" KBUILD_BUILD_VERSION=4-op9-usb3)
"${km[@]}" olddefconfig
"$src/scripts/diffconfig" "$inputs/kernel-active.config" "$out/.config"
"${km[@]}" -s kernelrelease
"${km[@]}" -j5 Image.gz qcom/sm8350-oneplus-lemonade.dtb
```

对照 `diffconfig` 的输出，确认 `QCOM_PMIC_GLINK` 和 `TYPEC_MUX_FSA4480` 已编入内核。测试镜像关闭了 `BATTERY_QCOM_BATTMGR`，下文会用同一份源码将该驱动单独编译成模块。空的用户空间 sysroot 用于复现发行版构建时的链接探测环境。

如果要分享编译产物，可在构建前将 `KBUILD_BUILD_USER` 和 `KBUILD_BUILD_HOST` 设为不含个人信息的值。默认构建会记录用户名和主机名，详见[内核可复现构建文档](../../../Documentation/kbuild/reproducible-builds.rst)。

## 在 postmarketOS 上启用 Type-C 正反插识别

这个内核的 PMIC GLINK altmode 客户端要等 ADSP 充电服务所在的保护域就绪。[pd-mapper v1.1](https://github.com/linux-msm/pd-mapper/tree/v1.1) 通过 QRTR 发布服务映射。测试机原厂 modem 固件中的 `image/battmgr.jsn` 把 `msm/adsp/charger_pd` 映射到实例 74。请使用本机固件里的映射文件，将它放在对应的 `adsp.mbn` 旁边。

下面的命令需要在使用 A 槽的手机上以 root 身份执行。脚本在临时挂载命名空间里只读挂载 `modem_a`。如果目标文件已存在，脚本会先比较内容，遇到差异就退出。

```sh
apk add pd-mapper pd-mapper-openrc
unshare -m --propagation private sh -eu <<'SH'
grep -qw 'androidboot.slot_suffix=_a' /proc/cmdline
fw=/lib/firmware/qcom/sm8350/OnePlus/lemonade
test -d "$fw"
mnt=$(mktemp -d)
trap 'umount "$mnt" 2>/dev/null || true; rmdir "$mnt"' EXIT
mount -t vfat -o ro,nodev,nosuid,noexec /dev/disk/by-partlabel/modem_a "$mnt"
if [ -e "$fw/battmgr.jsn" ]; then
    cmp "$mnt/image/battmgr.jsn" "$fw/battmgr.jsn"
else
    install -m644 "$mnt/image/battmgr.jsn" "$fw/battmgr.jsn"
fi
SH
rc-update add pd-mapper boot
rc-service pd-mapper restart
```

为保证 DWC3 写入事件缓冲区并维持 USB 网络共享，设备树还沿用了 SM8350 上游的 [USB 3 PHY 挂起修复](https://github.com/torvalds/linux/commit/a7dac91e56ae58e1479002e5b94fab73039f2e29)和 [U1/U2 进入条件修复](https://github.com/torvalds/linux/commit/8582f8cee2f015ff4b8c5df3221917f3878f4c2a)。

## 在 USB 3 和 USB 2 端口间切换

在这台 LE2110 上，如果把两个时钟都设在外层控制器节点，开机后主时钟只有 133 MHz，Windows 读取配置描述符时会超时。现在由外层节点设置 19.2 MHz 的模拟 UTMI 时钟，等它上电并解除复位后，再由 DWC3 子节点把主时钟设为 200 MHz。

[oneplus9-usb-link](oneplus9-usb-link) 由 OpenRC 管理，持续读取 USB 设备控制器（UDC）的状态和供电信息。

- 在 USB 供电正常的前提下，枚举停在 `default` 或 `addressed` 满 3 秒时，服务先尝试 High Speed，再允许主机重新协商两种速率。若仍然停滞，重试间隔依次为 8、16、32 秒，之后为 60 秒。
- 主机重启期间即使端口一直提供 5 V，新的总线会话也能触发恢复。重新绑定后，服务会等待新的 UDC 配置状态，避免把上次的 `configured` 误判为成功。恢复日志的 syslog 标签为 `oneplus9-usb-link`。
- 如果重新启停 PHY 仍无法完成枚举，服务可在原有 NCM/ACM 组合下重新探测内层 DWC3。它会保存并恢复 NCM 功能属性，让 NetworkManager 重新接管网卡，接口的统计计数仍然可读。高通外层控制器在此期间维持供电。
- 复合设备处于 `configured` 或 `suspended` 时，主机单独禁用 NCM 不会断开整条链路。实测在 12 次 ACM 双向通信期间停用并重新启用 Windows 的 NCM 网卡，SuperSpeed 链路保持已配置状态。

在仓库根目录运行 `python3 -B -m unittest discover -s tools/usb/oneplus9 -p test_usb_link.py` 可回归测试主机状态变化。测试使用模拟时钟和设备状态，不会重连实际 USB 设备。

### postmarketOS v26.06 上的 NetworkManager

`postmarketos-base-ui-networkmanager-usb-tethering-51-r0` 包中的 `50-tethering.sh` 会在已有的 `/config` 上再次挂载 configfs。主机重启后，USB 网络上线事件触发的清理操作可能同时移除 NCM 和 ACM 的配置链接。此时手机的 UDC 仍可能显示 `configured`，但主机已无法使用网卡和串口。

[调度脚本补丁](nm-tethering-reconnect.patch)保留发行版的 DHCP 逻辑。普通的网络上线、下线事件会保留 USB 功能绑定。只有在连接仍有效且明确切换 DHCP 模式时，才请求客户端重连。其他机型继续调用发行版脚本。

确认软件包版本一致后，在手机上将 `tools` 设为本目录的绝对路径，以 root 身份执行下列命令。NetworkManager 从下次事件开始优先使用本地脚本。

```sh
(
    set -eu
    vendor=/usr/lib/NetworkManager/dispatcher.d/50-tethering.sh
    override=/etc/NetworkManager/dispatcher.d/50-tethering.sh
    stage=$(mktemp -d)
    trap 'rm -f "$stage/50-tethering.sh"; rmdir "$stage"' EXIT
    cp "$vendor" "$stage/50-tethering.sh"
    cd "$stage"
    echo 'd5c61f1f69342f9305d7ace335d6d5ce3d6f136bce365c316b81168a6c80d7ae  50-tethering.sh' | sha256sum -c -
    git apply --check "$tools/nm-tethering-reconnect.patch"
    git apply "$tools/nm-tethering-reconnect.patch"
    sh -n 50-tethering.sh
    if [ -e "$override" ]; then cmp 50-tethering.sh "$override"; fi
    install -Dm755 -o root -g root 50-tethering.sh "$override"
)
```

发行版升级软件包后，请比较新版脚本与本地副本。等新版可以保留已有的 USB 配置，就可以移除本地覆盖文件。

## USB 供电监测和 OpenRC 服务

Linux 6.7 会把 PMIC GLINK 服务的状态变化通知已注册的客户端。后加载的客户端可能错过通知。此时，带[补丁](battmgr-live-query.patch)的模块可以通过驱动原有的串行请求路径主动查询一次 USB `ONLINE` 状态，收到成功应答后再启用通知。OpenRC 启动脚本只在原生 PMIC 端点已经绑定时启用这个选项。随后可从内核的 USB 电源接口读取在线状态、电压（µV）和电流（µA）。

LE2110 的设备树启用了 TI BQ27541 独立电量计。模块检测到该节点后，会跳过第二块电池的注册并忽略对应通知。测试机原先在 BQ27541 报告电量 100%、正在充电的同时，还显示一块电量 0%、正在放电的电池。应用补丁后，多余的电池消失，PMIC 仍能提供 USB 输入读数。

如需使用仓库中的 OpenRC 服务，请用前面构建内核的源码和输出目录编译配套模块。

```sh
tools="$src/tools/usb/oneplus9"
extra="$out/oneplus9-battmgr"
mkdir -p "$extra"
cp "$src/drivers/power/supply/qcom_battmgr.c" "$extra/"
patch -d "$extra" -p1 < "$tools/battmgr-live-query.patch"
printf 'obj-m := qcom_battmgr.o\n' > "$extra/Makefile"
"${km[@]}" modules_prepare
"${km[@]}" M="$extra" KBUILD_EXTRA_SYMBOLS="$out/vmlinux.symvers" modules
```

在 LE2110 上以 root 身份安装与运行中内核匹配的模块和服务。启动脚本会检查机型、设备树中的 SuperSpeed 配置和 200 MHz 主时钟设置。确认手机上 `extra` 和 `tools` 指向对应文件所在的目录。

```sh
install -Dm644 "$extra/qcom_battmgr.ko" /usr/local/lib/oneplus9-usb/qcom_battmgr.ko
install -Dm755 "$tools/oneplus9-usb-link" /usr/local/sbin/oneplus9-usb-link
install -Dm755 "$tools/oneplus9-usb-link.initd" /etc/init.d/oneplus9-usb-link
rc-update add oneplus9-usb-link default
rc-service oneplus9-usb-link start
```

**已有 `oneplus-telemetry` 的环境**可以另行使用[功率采集补丁](telemetry-power-supply.patch)。这个采集器的完整源码不随仓库提供，USB 枚举不依赖它。先核对原文件的 SHA-256 为 `b1dd52e4b8cf0e730ebfbfa100be4ca1ab7175c47d76b2e288433f7496551eb1`，再在副本上检查并应用补丁，安装后重启采集服务。功率面板使用 `oneplus_usb_input_power_watts` 指标。

在 SuperSpeed 设备树下，采集器读取内核电源接口，原版内核仍可沿用已有的固件读取方式。固件明确报告离线时记为 0 W，并结束当前计量区间。读取失败时将样本标为无效，缺失区间不计入累计电量和观测时长。

## LE2110 实测数据

表中为单路 TCP 的有效载荷速率，单位是十进制 MB/s。每种场景在两个方向各传输三次，取中位数。测试同时核对了 Windows 集线器报告的连接信息、手机和电脑两端的实际传输计数，以及 ACM 双向传输的内容。

| 测试场景 | 协商速率 | 手机发往电脑（MB/s） | 电脑发往手机（MB/s） |
| --- | --- | ---: | ---: |
| 主机后置端口，Type-C 插头正向 | 5 Gb/s | 188.47 | 147.42 |
| 同一后置端口，插头反向 | 5 Gb/s | 311.56 | 144.82 |
| 独立 USB 2 集线器，内层控制器恢复后 | 480 Mb/s | 44.28 | 38.63 |
| 保持接线，Windows 正常重启后自动恢复 | 5 Gb/s | 309.98 | 145.79 |
| 从后置端口换到独立 USB 2 集线器，自动恢复 | 480 Mb/s | 26.72 | 38.56 |
| 在同一 USB 2 集线器上重复传输 | 480 Mb/s | 44.18 | 38.67 |
| 接回主机后置端口，直接完成枚举 | 5 Gb/s | 250.22 | 151.49 |
| 手机从更新后的槽位正常启动 | 5 Gb/s | 268.30 | 142.40 |
| Windows 从 S3 睡眠恢复 | 5 Gb/s | 311.34 | 147.65 |
| Windows 从 S4 休眠恢复 | 5 Gb/s | 302.68 | 149.68 |
| Windows 完全关机后冷启动 | 5 Gb/s | 306.19 | 150.24 |

**重启和换口。** 每个方向传输了三次，每次 96 MiB。双向 SSH、双向 ACM 和通过 USB 上行的 HTTPS 请求均成功，HTTPS 证书校验通过。Windows 正常重启时，手机检测到主机复位，先经 High Speed 恢复。按 Windows 报告的启动时间计算，6 秒后 SuperSpeed 已完成配置，网卡检测到载波。切换到独立集线器时，手机也触发了恢复。接回后置端口时则直接协商到 SuperSpeed。

**保持线缆连接。** 另一次台架测试用临时夹具把 SuperSpeed PHY 切到 Type-C 未使用的差分对，USB 2 信号线保持连接。Windows 随即使用同一控制器的 USB 2 配套端口，恢复差分对后又切回 SuperSpeed。两种状态都能传输 TCP 和 ACM 数据。只有这项台架测试需要夹具。

**睡眠、休眠和冷启动。** Windows 电源事件记录确认了 S3、S4 和冷启动。移动热点在接入交流电时会请求离开模式（Away Mode），因此 S3 测试临时关闭了该模式，并在唤醒后恢复原设置。电脑离线时，手机通过 Wi-Fi 验证了公网 HTTPS 访问。每次恢复后都检查了 USB 上的双向 SSH、ACM、USB 联网和移动热点状态。

## 制作临时启动镜像

从当前 A 槽读出 Android boot v2 逻辑镜像和它内嵌的 DTB。工具要求镜像采用 4096 字节页，源 DTB 使用 High Speed 外设模式，原有 ramdisk 中包含匹配的 `phone-ncm.sh`。完整分区转储可能带有额外填充，无法直接通过长度校验。

[设备树脚本](apply-active-usb3.sh)把板级片段应用到本机 DTB，保留原有的 PCIe、Wi-Fi 和稳压器设置。[重打包工具](repack-usb3.py)会逐项检查属性变化是否仅限于允许的 USB 改动，核对从源码编译的 USB 连接关系，再更新原启动脚本的速率上限。

```sh
tools="$src/tools/usb/oneplus9"
fragment="$src/arch/arm64/boot/dts/qcom/sm8350-oneplus-lemonade-usb3.dtsi"
sh "$tools/apply-active-usb3.sh" "$out/scripts/dtc/dtc" "$src" "$fragment" \
    "$inputs/lemonade-original.dtb" "$out/lemonade-active-usb3.dtb"
python3 "$tools/repack-usb3.py" "$inputs/boot_a-original.img" \
    "$out/arch/arm64/boot/Image.gz" "$out/lemonade-active-usb3.dtb" "$out/boot-usb3.img" \
    --source-dtb "$out/arch/arm64/boot/dts/qcom/sm8350-oneplus-lemonade.dtb"
```

以上命令只生成 `boot-usb3.img` 文件，不写入手机分区。若输入校验失败，请核对镜像布局、设备树和内核版本。输出镜像沿用了本机的 ramdisk，可能包含启动配置、密钥或设备标识，请仅留在本机测试。

## 补丁来源与许可

内核与用户空间工具分别授权。下列五个独立脚本按 [GPLv3（仅限第 3 版）](COPYING.GPL-3.0) 分发，它们不编入内核。

- [设备树处理脚本](apply-active-usb3.sh)和[启动镜像重打包工具](repack-usb3.py)
- [USB 链路监控程序](oneplus9-usb-link)和 [OpenRC 启动脚本](oneplus9-usb-link.initd)
- [USB 状态回归测试](test_usb_link.py)

| 组件 | 许可 | 来源与改动 |
| --- | --- | --- |
| Linux 内核及[电池管理补丁](battmgr-live-query.patch) | [GPL-2.0-only](../../../COPYING) | 内核附带系统调用例外。补丁修改 [qcom_battmgr.c](../../../drivers/power/supply/qcom_battmgr.c) 的延迟查询和电池注册逻辑。 |
| [LE2110 设备树片段](../../../arch/arm64/boot/dts/qcom/sm8350-oneplus-lemonade-usb3.dtsi) | [BSD-3-Clause](../../../LICENSES/preferred/BSD-3-Clause) | 保留设备树文件的原有许可。 |
| [NetworkManager 调度脚本补丁](nm-tethering-reconnect.patch) | [GPL-3.0-or-later](COPYING.GPL-3.0) | 基于 postmarketOS 的 `50-tethering.sh`（Copyright (c) 2023 Dylan Van Assche），2026-11-22 调整了 LE2110 的 DHCP 重连逻辑。 |
| [USB 功率采集补丁](telemetry-power-supply.patch) | [GPL-3.0-only](COPYING.GPL-3.0) | 2026-11-22 为 `oneplus-telemetry` 增加内核供电读数，并区分断电和采集失败。 |

### 功率采集补丁声明

维护者于 2026-11-17 借助 AI 编写了补丁所针对的 `telemetry.py`。发布前已从开发记录还原该版本，核对了[上文列出的 SHA-256](#usb-供电监测和-openrc-服务)，并验证应用补丁后的文件与测试机使用的版本一致。

GPLv3 授权覆盖本仓库分发的补丁内容，包括改动和所引用的原代码片段。完整采集器、其他服务和外部依赖未随补丁发布。没有安装采集器时可以跳过该补丁，USB 枚举和断线恢复不依赖它。
