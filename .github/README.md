# 一加 9 的 USB 3.0 外设模式

这份 Linux 内核源码为运行 postmarketOS 的一加 9 标准版（LE2110，`lemonade`）启用 USB SuperSpeed。手机通过同一根线提供 USB 网卡（NCM）和串口（ACM）。接入 USB 3 端口时可以协商到 **5 Gb/s**，接入 USB 2 端口时可以回落到 **480 Mb/s**。

[构建、安装与测试记录](../tools/usb/oneplus9/README.md) · [设备树改动](../arch/arm64/boot/dts/qcom/sm8350-oneplus-lemonade-usb3.dtsi) · [内核配置片段](../arch/arm64/configs/lemonade-usb3.config)

## 适用范围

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

Linux 内核沿用 [GPLv2（仅限第 2 版，附系统调用例外）](../COPYING)，LE2110 设备树沿用 BSD-3-Clause。五个独立用户空间脚本和可选的 USB 功率采集补丁采用 [GPLv3（仅限第 3 版）](../tools/usb/oneplus9/COPYING.GPL-3.0)。NetworkManager 调度脚本补丁保留 GPLv3 或更高版本。

详见[各组件许可](../tools/usb/oneplus9/README.md#补丁来源与许可)和[功率采集补丁声明](../tools/usb/oneplus9/README.md#功率采集补丁声明)。
