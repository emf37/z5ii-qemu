# qemu-nikon-z5ii

[English](README.md) | [简体中文](README_ZH.md)

面向 **Nikon Z5II** 的 QEMU 10.2.4 补丁集。机器名 `nikon-z63` 及其共享设备模型继承自 Z 6III 项目，
但本仓库记录的所有行为、模型和验证都**只针对 Z5II 机器和 Z5II 自己的固件**。
Z5II 的 RTOS 跑在三个 Cortex-A53 核上，Linux 跑在第四个核上，真实的 ex2270 机身 MCU 固件
在旁边一个建模的 Cortex-M4 上运行。相机能启动到自己的 GUI，以 1280x960 显示拍摄菜单，
通过真实的 MCU 按键路径（`mcu-keys=`）接受按键，并接受 `z5ii-tools/z5ii_qemu_ui.py` 发来的
确定性合成按键敲击。

本仓库不包含任何相机固件或来自相机的数据。

```
patches/     95 个针对 QEMU v10.2.4 的补丁（git format-patch；用 git am 应用）
z5ii-tools/  本 README 用到的脚本，随补丁一同加入
SHA256SUMS   机器点亮所依据的固件文件的哈希
COPYING      GNU General Public License version 2
```

补丁 0001–0061 是来自 Z 6III 项目的共享 `nikon-z63` 机器及其设备模型。补丁 0062–0095 是 Z5II 的
点亮、显示、交接、实时取景状态、工具、SNOR 回写、实时取景/保存、真实 MCU 按键、RTOS CPU3 交接、
关机、SD 握手、回放 YUV 绘制、静帧捕获 front 请求、CH+ 诊断节拍、SD 插槽 1 存储、
板级/UI 与合成 MCU 传输修复、固件原生 CH+ 重新武装、CAPTG C5A 阶段时长、SNOR 设置存储记录、
I2C 眼传感器与 0x8A 触摸复位、D980 keepalive 等补丁。
下面的命令在打好补丁的 QEMU 源码树里运行，那里有同一份 `z5ii-tools/` 目录。
当 `Z5II_FW` 和 `Z5II_UI_QEMU` 指向你的固件目录和 QEMU 可执行文件时，
这些 Python 脚本也可以直接从本仓库的副本运行。

## 已能工作的部分

- **启动。** Z5II RTOS 在 CPU 0–2 上启动并运行，没有未建模的访问。真实的 `ex2270` 机身 MCU
  镜像跑在第五个 CPU 上。
- **Linux 交接。** RTOS 把 LI 成员（内核、设备树、initramfs）从 SNOR_USER 窗口里拷出来，
  并通过释放控制器自己释放 CPU3（邮箱入口 `0x40160000`，再经 DRAM 蹦床跳到 `0xA07800000`）。
  不需要 `li-image=`/`cpu3-entry=` 之类的替身。在 CPU3 等待 GPIO bank 4 bit 0（`0x0d151404`）
  期间，QEMU 给 RTOS 加载的设备树补上 initramfs 范围、去掉 UART 的 `console` 属性，
  并把 CPU3 的 PPI 移到 Group 1 非安全侧，于是 UART0 上有了固件自己的异常报告器和一个
  BusyBox shell。
- **NAND 预置。** `z5ii-tools/nand_provision.py` 用固件自己的写入例程 `0x411590ec`
  把 LI NISI 容器写进 ANAND 卷 0，然后让 loader 把它读回来。
- **显示。** 显示单元 1 输出 1 驱动 1280x960 扫描输出。2D GFX 引擎渲染菜单画布，
  图层 0 通过 YYUV+A 带 alpha 合成。`scanout-dump=` 大约每秒把画面写成一个 PPM。
- **菜单与按键。** 正常启动时，固件自己的 APPLV MENU 路径在按下 MENU 键后打开
  PHOTO SHOOTING MENU；旧的 `liveview-ready` 就绪垫片不再需要（并且默认关闭）。
  可到达的页签（照片拍摄、动画录制、自定义设定、播放、设定和网络）及其子菜单都能渲染和响应。
  在测试过的启动中，`center` 打开一个子菜单，`ok` 在回放显示选项里切换对焦点复选框，
  并在双格式录制的 PB 插槽列表里选中插槽 2。
- **回放 YUV 路径。** 深入回放的导航（`menu → down → down → ok → right → right → center → play`）
  能到达由 `0x4604a001` 提交、绘制到 YUV 目标的 GFX 绘制。补丁 `0077` 实现了这条黑 alpha
  绘制路径，扫描输出随之变化，无需 `gfx-skip-unmodelled`，也不会触发模型拒绝。
- **真实机身 MCU 按键。** 使用真实的 `ex2270` 镜像时，`mcu-keys=` 机器属性（启动时指定，
  或运行时 `qom-set /machine mcu-keys`）驱动 MCU 自己的按键扫描，真实的 MCU 向 EXPEED
  发送 family2 kind 1 开关报告。通过这条路径已验证：`menu`（`0x43`，打开拍摄菜单）、
  `ok`（`0x4a`）、`up`/`down`/`left`/`right`（`0x24`/`0x25`/`0x23`/`0x22`）、
  `iso`（`0x16`）、`fn`（`0x3b`）、`exp-comp`（`0x15`）、`half`（`0x07`）、
  `af-on`（`0x1b`）和 `play`（`0x44`）。ex2270 的按键任务不轮询 Z 6III 的 FMPI2C1 扩展器：
  它扫描一个 5x6 的低有效 GPIO 矩阵（行 PF2..PF6，列 PF7..PF12），外加直连的低有效 GPIO 按键。
- **触摸路由与 I2C bank 3 传感器。** 背屏触摸控制器位于 I2C bank 0 地址 `0x55`（与 Z 6III 一致），
  复位/供电同时支持 GPIO port 9 bit 15（`0x8C`）与 Z5II 板级选择脚 bit 13（`0x8A`）。
  I2C bank 3 上的 `0x48`（环境温度，补丁 `0081`）和 `0x38`（`EyeSensorDeviceS` 取景器眼传感器，
  补丁 `0089`）由独立的最小替身处理，不再别名到触摸模型。
- **SNOR_USER 回写。** 通过串行 NOR 控制器发出的擦除和页编程现在会以相同偏移回写到
  `snor-user=` 镜像文件（`snor-user-save=on`，默认）。固件把设置日志和掉电 RAM 转储
  存在 SNOR_USER 里，所以这些写入不会再随 QEMU 退出而消失。和 `nand=` 一样，每次运行
  请用镜像的副本；设置 `snor-user-save=off` 可保持输入只读。
- **真实实时取景捕获管线。** 有了记录 0x63 的最小参数表（`snor_user_sensor_tables.py`）
  和 RTOS CPU3 交接路径，正常启动会自己开始实时取景：一旦 UART0 上出现 Linux shell 横幅，
  Z5II 固件自己的 APPLV 实时取景/捕获路径就已经配置好引擎 151、1518 和 1543，
  z9lab 原始管线正在产出真实的帧。用合成 SNOR_USER 的一次正常启动运行，达到了 143–174 帧、
  三路输出（`640x480` NV12、`1280x852` NV12、`1920x1080` NV16）、拒绝计数 0，
  没有接 GDB，也没有事件注射。`z5ii-tools/z5ii_liveview.py` 现在默认检查这条正常启动路径；
  `Z5II_LIVEVIEW_DRIVE=1` 仍允许使用旧的确定性 GDB 事件序列（`sub_4E11E74`、捕获初始化
  和 event1508 使能）作为后备。输入仍然是合成的 `NZ9RAW1` 条带文件，不是物理传感器。
- **可选的声明式 liveview-ready 状态。** 补丁 `0074` 之后，补丁 `0067` 的
  `-machine liveview-ready=on` 垫片默认关闭。它仍能在 Linux shell 横幅到达 UART0 时
  把五个 APPLV 就绪字写一次，但正常的 RTOS 启动和 APPLV MENU/实时取景路径已经不需要它。
  设置项 `0x208C`（存储地址 `0xA03EB4D0C`）在这次启动中已被固件自己的设置初始化清零，
  所以这个垫片不写它。
- **SD 插槽 1 存储（`sd-card=`）。** 补丁 `0080` 把一个 2 的幂大小的原始 SD 镜像
  （`-machine sd-card=<path>`）挂到插槽 1（`0x17820000` 处的 `F_SDH30`，
  低有效的 `EXS +0x000C` bit 0 卡检测，`Z63_SPI_EXS_UHS2_1_F_SDH30_ALL`），
  后端是 QEMU 的 `TYPE_SD_CARD`（`SDBus`），支持 SDHCI 3.0 命令/PIO/SDMA/32 位 ADMA2 传输
  （由 Host Control 1 `+0x28` 的 bit 4:3 选择）以及 NoC Group 12 DRAM 平铺。
  已在 Z5II `Ver.01.20.i0` 上通过 `z5ii-tools/verify_sd_slot1.py` 验证：1 GiB SDSC FAT32
  挂载（`[-E-]` → `[ 120]`，创建 `DCIM/` + `NIKON/Z5_2/`），1 GiB 和 4 GiB SDHC（`CCS=1`）
  的插卡/机内格式化（`[ For ]` → MBR + FAT16B/FAT32 `NIKON Z5_2`），机器 `system_reset`，
  以及在设置静音模式并通过 GDB stub 注射已知静帧作业事件链的情况下，把全尺寸 `6048x4032`
  JPEG + `NC_FLLST.DAT` 回写到插槽 1（验证脚本就是这么驱动的；自然的快门释放完成仍未建模）。
  省略 `sd-card=` 时，默认行为不变。
- **正常关机与持久化。** 真实机身 MCU 的 `power=off` 路径现在会跑完整个关机状态机：
  EXPEED 保存设置和掉电 RAM 转储（`sub_4E9CADC`、`Z63_RAMDMP`），发出 `SysC_Sus`，
  完成 WaitShutdown 阶段的工作者，把 CPU 1/2 按在复位状态，并执行 WorkSRAM 掉电
  （`pc=0x82012f0`），这会放开电源保持线并让 QEMU 关闭（`Z63_POWER`；
  用 `power-off=shutdown` 验证过：QEMU 退出码 0，SNOR_USER 镜像哈希发生变化）。
  Z5II 掉电转储加载 PC `0x40c07cb4` 与 Z 6III 的 `0x40c07914` 一起被接受。
  菜单修改通过 SNOR_USER 回写在重启后保留；旧的显式 DS 保存事件仍以 `Z5II_UI_SAVE_DS=1`
  的形式提供。

### 尚不能工作的部分

待办事项，按优先级排列：

1. **固件原生 CH+ 连拍** —— 活动序列仍在三帧后收尾，但补丁 `0094`/`0095` 让收尾
   front 写入完成第 4–5 帧，因此合成基线不开 keepalive 也能到五帧（keepalive 仍可用）；
   但还不是无上限的按住快门连拍：开启 `primary-d980-native-burst-model=on`（补丁 `0083`）、
   `event1508-front-slot-model=on`（补丁 `0084`）并使用 `snor_user_record.py`（补丁 `0087`）
   生成的 SNOR_USER 镜像后，固件自己的 CAPSEQ 和 CAPTG 状态机会跑出前三枪，D980 写入器
   随之跟进。探针 `z5ii-tools/chplus_probes/capmap125.py`（补丁 `0088`）在这条路径上
   **不做任何运行期状态 poke**：五个释放设置来自 SNOR 记录 0x10，TPJ 的 `p2c` 字来自
   `snor_user_param_fix.py`，`0xA03D2965C` 在固件自己的 change-flag 分发器
   `sub_4E3710C(0x40E93A14, 0x1000)` 处理 `0x4002216` 项时自行变成 0x11（=17）
   （探针只用 GDB 标记该 change-list 项及其 storage，从不写 `2965C`）。该次分发的 bit-96
   边沿会把 ready 位 `0xA03D2942C` 清掉，探针调用固件自己的 ready 事件入口
   `sub_4E5FCE4(0x60)` 再把它置回。随后按快门到达 `B184=14`、首帧、46 ms 后的第二个
   front 模式 2→3、CAPTG 状态 19 的握手（C58、C59、C5A、C5B、C5C、C5E）、第三帧，序列
   回到待机。**为什么停在三帧（补丁 `0090`）**：第三帧之后固件结束它自己的序列——CAPTG
   回调发出 `0x4190102`，`sub_4DCF1D8` 把它转成发给 CAPSEQ 的 `0x2000`，CAPSEQ 走
   `12→13`，engine150c 被停掉（`active` 从 `0x7f1f` 变 0；部分运行改走 `sub_4DD48C0(5)`
   发 `0x80000000` 的 abort 收尾，帧数同样是 3）。约 5.6 s 之后（CAPSEQ state 8 之后）固件又写了两组通道 0 的 front 2→3；
   合成镜像上的时间戳日志显示引擎停路径在约 38.68 s 清掉 unit `0x4000`，
   而这两组写入在约 38.86 s 与 38.90 s 到达（晚 176–217 ms），旧的
   `engine150c_active & 0x4000` 门控把它们都丢掉。开启可选的
   `primary-d980-keepalive-model=on`（补丁 `0090`，叠加在 native burst 模型上）
   后，上述 front 写入会武装并完成第 4、第 5 帧。补丁 `0094` 在引擎随后停止时
   完成已被接受的 native-burst 帧；补丁 `0095` 在 native-burst 引擎停清掉 unit
   `0x4000` 后记录一个 300 ms 有界 cleanup 窗口，并让 D980 的
   arm/source_ready/receive 在该窗口内把引擎视为 active。开启 `0095` 后，合成
   基线无 keepalive 达到 5 帧（`SEQ=8`、`SUB=0xD`、`TG=5`）；真实 SNOR + 合成
   record 0x10 无 keepalive 达到 4–5 帧，完整真实 SNOR（生效字段修改）无
   keepalive 达到 5 帧，keepalive 仍达到 5 帧。已排除的原始原因：
   `PostReleaseBurst`（把 `0x1A07` 改成 10 仍是 3 帧）、C5E 握手标志（第 3 帧后
   注射 `0x4190301` 也没有第 4 帧）、SD 卡是否插入，以及定时器环
   `0xA04786C60`（镜像里没有 CPU 侧读取它的地方）。仍未解决：这不是无上限连拍——
   固件自己仍然在每轮三帧后收尾（`SEQ=8`、`SUB=0xD`、`TG=5`），而不是按
   71/89 ms 计划间隔做按住快门的连拍，第 4–5 帧来自收尾 front 写入而非重新启动的
   `engine150c`（观测到 `active` 为 0 或 6，不再是 `0x7f1f`）；资源 0x44 的其余字
   位于 SNOR bank 0x13 的出厂数据区；合成 SNOR 用 VR/IBIS 单元固件容器
   `vr2270_010000.bi`（`NikonBVR` 记录）填充该区，而加载器只做原始拷贝、没有解码器，
   因此合成镜像无法从该文件恢复真实时序表。补丁 0086 的 `+0x3C` 值是声明的，不是
   恢复出的传感器时序。`primary-d980-burst-model` 仍然只是一个 QEMU 节拍的诊断模型。

2. **自然的单张静帧释放** —— 仅靠按键的释放能到达第一个 D980 帧，然后停在
   `0x205F4 == 0x10000`；JPEG 生成和 SD 回写目前需要通过 GDB 注射静帧作业事件
   `0x4110004`、`0x4110008` 和 `0x40D000D`。
3. **静帧拍摄后的实时取景恢复** —— 尚不能自动完成。
4. **Z5II 动画录制与视频流** —— 共享的 Z 6III 视频模型仍需针对 Z5II 适配和验证；
   模型关闭时视频输出为 0 帧。
5. **USB、真实镜头协议和 Wi-Fi/蓝牙** —— 仍不完整；镜头通信目前在使用处依赖
   合成的 `lens=on` 应答。
6. **设置项 `0x208C`、特性开关 77/78 和事件 40 的产品含义** —— 内部机制已追清，
   但面向用户的功能名称未知。
7. **真实的传感器/校准数据** —— 实时取景使用合成的 `NZ9RAW1` 条带，记录 0x63 是一张
   最小的声明式表，SNOR_USER 是合成的而不是从机身恢复的出厂数据。
8. **针对近期修复的专门 UI/视觉回归** —— 补丁 `0081` 已编译并通过 SD 回归，
   但竖屏 op-2 扫描输出和 I2C/GPIO/APPLV 修复还没有专门的菜单/截图比对；
   补丁 `0082` 只在合成按键帧层面检查过，完整的合成对端菜单导航抓图仍待完成。

详细发现与限制：

- **实时取景参数数据是合成的。** 正常启动现在不需要 GDB 就能启动固件自己的实时取景路径，
  但记录 0x63 的参数表仍然是最小的声明式填充，不是恢复出的校准数据。z9lab 捕获模型消费
  合成的 `NZ9RAW1` 条带；物理传感器协议和真实校准表既没有建模也没有恢复。
- **静帧拍摄会写入挂接的插槽 1 SD（`sd-card=`），但自然的快门释放、实时取景恢复、
  动画录制、USB、镜头和 Wi-Fi/蓝牙仍不完整。** 挂接 `sd-card=`、设置静音模式、
  `primary-d980-source-bit0-model=on`，并经 GDB 注射静帧作业事件 `0x4110004`、
  `0x4110008` 和 `0x40D000D`（`verify_sd_slot1.py` 用的那条链）后，静帧拍摄会运行
  `engine150c` 单元 `0x401e`、一帧 D980 DMA，`engine15e2` 编码出一张合法的全尺寸
  6048x4032 JPEG（外加预览/缩略图 JPEG），固件通过 32 位 ADMA2 把
  `DCIM/xxxNZ5_2/DSC_nnnn.JPG`（Exif `"NIKON Z5_2"`、`"Ver.01.20"`）和 `NC_FLLST.DAT`
  写到插槽 1 的 SD 镜像里。不挂 `sd-card=` 时，同一条链在 RAM 层面验证 JPEG 生成
  （`A03FB91DC` 保持为 0，`A03FB91C0` 保持 `0x405f`、不带 `0x10000` 位，
  且拍摄后实时取景还不会自动恢复）；仅靠按键的释放仍停在释放状态 `205F4==0x10000`。
  `movie` 键会改变扫描输出，但视频流模型仍然关闭、0 帧；共享的 Z 6III 视频模型仍需
  针对 Z5II 适配/验证。`mcu-keys=half`/`full` 配合 `lens=on` 仍依赖真实 MCU 按键/触点
  路径的时序，所以拍摄实验可能需要重试或上述注射事件。
- **少数键名在 Z5II 上没有对应开关。** ex2270 固件里没有 FMPI2C1 基址（`0x40006000`），
  也没有 `IoExpCyc` 任务，所以它从不发出 Z 6III 在 `0x22`/`0x23` 的扩展器读取；
  它的按键路径是补丁 `0071` 建模的 GPIO 矩阵和直连引脚。`ss-up`/`ss-down`/`ss-left`/
  `ss-right` 和 `illuminate` 被 `mcu-keys` 接受，但都是空操作，因为这个机身的开关表里
  没有这些开关。拨盘、模式拨盘、照片/视频拨杆和电源开关以 `mcu-keys` 控件的形式暴露
  （`dial-main`、`dial-sub`、`mode=`、`lever=`、`power=on|off`）。`power=off` 现在会完成
  完整的关机和掉电。
- **SNOR_USER 是合成的。** 真实的出厂参数分区还没有从机身读取过。`snor_user_build.py`
  用固件组件构建点亮用镜像；`snor_user_param_fix.py` 施加五项声明式的合成解锁
  （把对象 34 的循环计数清零；把 `tpj` 资源 31 的 `+0x120` 从 `0xffffffff` 改成 1，
  供 CAPSEQ 超时路径使用；把 `0x46300100` 处 0x100 字节的 `vr` 载荷块清零，
  否则它会压制正常启动的实时取景；在 `vr` 资源 0x44 的 `+0x3C`（`0x4630043C`）写入
  7100，作为 CAPTG 的 C5A 阶段时长；把 `tpj` 资源 31 的 `+0x2C`（`0x462EBC2C`）从
  0x10101010 填值清成 0，即 CAPSEQ 经 `*(0xA03D159A8)` 读取的 CH+ 计划字，没有它是
  CAPSEQ 的 5/19 状态稳定不下来的原因）；`snor_user_sensor_version.py` 把记录 0x63
  `+0x117014` 处的 Z5II 传感器版本字段设为 `11 00`；`snor_user_sensor_tables.py`
  写入最小的记录 0x63 选择器/参数表；`snor_user_record.py` 写入 SNOR 设置存储记录
  0x10（两个 bank，block 2..7 与 block 10 的声明字段）和 0x57，让固件自己的设置
  加载器接受这个镜像（记录 0x10 是设置块存储；`sub_4EA10CC` 还要求记录 0x57 也
  有效，否则整条设置记录都被拒绝）。这些都是诊断用输入，不是恢复出的校准或单机数据。
- **CH+ 连拍释放定时器的消费者仍是诊断模型，不是固件原生的链路。**
  固件原生的 CH+ 路径自己已能跑到三帧，加上 `0090` 的 keepalive 模型能到五帧（见待办 1），
  但那里的第 4–5 帧来自第 3 帧后约 5.6 s 的固件收尾 front 写入，而不是这个定时器。下面这条释放
  定时器节拍仍然是 QEMU 侧的。在测试的 CH+ 路径上，固件让
  `engine150c` 保持在掩码 `0x7f1f`，并在 `0xA03D20610` 写入释放计划（CH+ 12 位 71 ms，
  14 位 89 ms）。释放事件 `0x40D000C` 状态 2 经 `sub_4E4F7FC`、`sub_4E03914/39E8` 和
  `sub_4E016E0` 到达 `sub_4EF72A8`，在共同的 44 ms 偏移之后调度 27000 us / 45000 us
  定时器（18 ms 的差值正好对应 71 ms 对 89 ms）。补丁 `0079` 加入了可选启用的
  `primary-d980-burst-model` 诊断，它按精确的虚拟 `due_ns` 网格给 D980 请求/完成定节拍
  （71 ms：31 帧；89 ms：34 帧），但固件自己的释放定时器消费者还不会发出下一个 D980
  请求：释放评估器停在 `0xA03D205F4 == 0x10000`，`0xA03D29640/2964C/29694/29698` 处的
  释放状态和标志以及状态位 0/67 仍被阻塞。定时器环 `0xA04786C60` 并不是缺失的
  消费者：它只是普通 DRAM，背后没有 MMIO/IRQ，而且镜像在初始化后从不回读它
  （从 boot、按键到三帧全过程的动态监视：2621 次访问全是写——`sub_4F296B4` 的初始化
  以及 `0xA04786C80/C84` 处的 `sub_4F2ADE0` 计数器；静态扫描：只有封装函数
  `sub_4F297B0/4F29710/4F29614/4F29760` 引用它，其中三个没有调用者）。在第三帧之后
  注入释放定时器事件 `0x40D000C` 状态 2（带新时间戳的 `sub_4E3129C`）同样不会产生
  第四帧（`capmap146`：`RESULT frames 3`）。这仍然是一个 QEMU 侧的诊断节拍模型，
  不是固件原生的释放链路。
- **固件原生的 CH+ 第二帧（补丁 `0083`）。** 用硬件 watchpoint 跟踪 CAPSEQ 状态
  （`0xA03D158EC`；子状态 10–19 落在 `0xA03D158F0`）和 CAPTG 状态（`0xA03D148B4`）：
  第一枪跑 CAPSEQ `17→18→19→1→2→3→4→5`、CAPTG `13→14→15→17→18→19`，
  在 CAPSEQ 2 里 `engSTOP → START 0x4006`，在 CAPSEQ 3 里写 D980 front 模式 2→3，
  围绕首次 DMA 相隔 46 ms 写了两次。随后固件在 CAPTG 19 里等待标志 C5E
  （`0xA03D14C5E`，由事件 `0x4190301` 置位）。注射 C5E 后它跑 CAPTG `19→20→21→22`、
  CAPSEQ `5→6→7→8→10`，并在不重启单元 `0x4000` 的情况下写出第三次 2→3，
  而单帧模型把它丢掉了（每个输入 epoch 只武装一次）。补丁 `0083` 让单元 `0x4000`
  活动时的每一次通道 0 2→3 都重新武装写入器：在这条 CH+ 路径上得到 3 个 D980 帧
  （任何注射之前 2 个），模型关闭时 1 个。把一次触发当作对上一槽位的确认是模型内部的
  记账：固件把 +0x20c 使能为 `0xe0240048`（少数为 `0xe0240068`），其位为 3、5/6、18、21
  和 29–31，因此 group1 bit 26 在 IRQ 和 +0x210 读回中都被掩码挡住，镜像从不 W1C 它。
  产生这些数字的探针在 `z5ii-tools/chplus_probes/`，是构建主机上实际运行的那份。
- **引擎停止之后的 CH+ 第 4、5 帧（补丁 `0090`）。** 停在 3 帧是固件结束自己的序列，
  不是 D980 模型里的帧数上限。开启可选的 `primary-d980-keepalive-model=on`（需要
  `primary-d980-single-frame-model`，并与 `primary-d980-native-burst-model=on` 一起用）后，
  只要 `primary_d980_frames > 0`，`primary_d980_receive`、`primary_d980_single_tick` 和
  `primary_d980_single_mode` 里的 `engine150c_active & 0x4000` 检查就会放宽，已武装的单帧
  也被视为 source-ready，因此在 `engine150c` 停止期间发出的 front 2→3 写入仍能武装并完成
  D980 帧。它默认关闭，首帧之前行为完全不变。探针 `capmap149.py` 和 `capmap150.py` 在
  `z5ii-tools/chplus_probes/`（`capmap150.py` 得到
  `RESULT frames 5 2965C 17 20ED4 1 2942C 0`，D980 日志有 5 次 DMA，其中 `frames=4`/`frames=5`
  时 `primary=0`，串口日志里 `exception` 为 0 行）。
- **CAPTG 握手的阶段链（补丁 `0084`）。** 固件的 event1508 工作者是单一对象
  （`0xA0280D8C8`，也可通过指针槽 `0xA030548F8` 到达），它的 state 就是 `0x15080000`
  寄存器组。为完成 CAPTG 19 的握手，它在 `0x15080044` 里使能槽 9（bit `0x200`），
  对通道 11（`0x150800b8`）写模式 3，然后等待 `0x15080048` 里的 pending bit 9；
  运行器（`sub_4AE1900`，分发码 254）对每个 pending 位做 W1C 并调用槽回调——这里是
  `sub_4DF203C`，它发出事件 `0x4190301` 并置起 C5E。模型此前只在节拍 tick 里产生
  pending bit 0/1。其余握手标志来自一条阶段定时器链：SIG bit `0x40` → C59、
  `0x200` → C5A、`0x400` → C5B、`0x2000` → C5C，每一位由一个通知器发出
  （`sub_4DED4B4`、`sub_4DED50C`、`sub_4DED58C`、`sub_4DED674`，以
  `[0xA03D14F30] == 7` 为门槛），通知器由调度器 `sub_4DE9008` 经 `sub_4DEA740`/
  `sub_4DEDCD8` 武装在 `0x0E001000` 的 multi-IO 定时器块上。C5A 定时器的时长是
  `sub_4DE8B10()` = `10 × resource(0x44)[+0x3C]` 微秒（当 `[0xA03D14F58] == 0`；
  相邻的 `sub_4DE8A9C` 把 `+0x28` 读进 engine150c 的计划字 `0xA03D150CC`）。
  资源 0x44（`sub_4DF4394`）位于 SNOR bank 0x13 偏移 `+0x400`（`0x980400`），
  它的描述符从不置"已加载"标志（`0xa1bf5fcbc` 处的 RAM 副本在启动和 CH+ 期间
  一直为零且从未被写入），所以固件原地读取 SNOR 字节。合成 SNOR 在这里放了
  VR/IBIS 单元固件容器 `vr2270_010000.bi`：3201 个 `0x106` 字节记录（6 字节头加
  `0x100` payload，第一条记录含 `NikonBVR`；剥离后的 payload `0xC8000` 已超过
  bank 0x13 的 body `0x9FFFC`），所以 `+0x400` 处是带 `f9` 标记的固件流而不是时序表，
  于是定时器被武装成 `0xba229ae8` 微秒。资源加载器一族（运行期 `0x40d70d90` =
  `sub_4C26E08`）只做原始拷贝或 DMA 拷贝辅助，没有解码器；真实字段值是固件包中
  不包含的出厂 SNOR 数据。在镜像里改写 `+0x28..+0x30` 会让机身 MCU 在
  启动时崩溃，所以补丁 `0086` 只写 `+0x3C = 7100`（71 ms）：定时器随后被武装成
  71000 us，C5A 被置起，SIG `0x400`/`0x2000` 接踵而至（C5B、C5C），在开着 `0083` 和
  `0084` 时运行达到 3 个 D980 帧，**无需任何事件注射**（CAPTG `19→22`、
  CAPSEQ `5→6→7→8→10→11→12→13`，约 10 s 内回到待机）。C59 的定时器（500 us）和
  滴答都正常。真实出厂 SNOR dump（不随仓库提供）的 0x46300000 分区存放明文 `CAPC`
  时序表而非 VR 单元容器；在合成基础镜像中换入真实 resource 0x44 与 resource 0x1f
  表后，CH+ 达到 3 帧原生 / 5 帧 keepalive D980 帧（SEQ=8，SUB=d，TG=5）。
  补丁 `0091` 把槽 9 完成与固件握手状态对齐：CAPTG `0x4000` 回调要
  花费接近一个时序周期才进入状态 19（`0xA03D148B4`）并经 `sub_4DEA5A4` 与
  `sub_4DDD250` 置起 C58（`0xA03D14C58`）；完成若在 C58 之前到来，槽回调的
  `0x4190301` 会在握手状态就绪前运行，链停在两帧（SEQ=5，SUB=0x13）。补丁 `0091`
  在 C58 置起前挂起完成（C58 紧随 CAPTG 进入状态 19 之后置起），每毫秒轮询一次
  （最多 5000 次）。补丁 `0093` 在挂起等待 C58 期间保持 channel 0 帧边界。
- **RawAdBits 与释放设置诊断。** `RawAdBits` 是 DSID 0x0508，位于 `0xA03E9D010`
  （1 = 14 位，0 = 12 位）；释放间隔表在 `0xA02B7CC90`（CH+ 12位列偏移 +8，
  14位列 +12）。在当前的合成路径中 RawAdBits 不会传播到间隔选择器 `0xA03D29688`
  （89 ms 的验证是强制置该位的）。真实关机会把整个设置块直接持久化到 SNOR（`0x480c88`），
  `0xA0294F278` 和 `0xA02962684` 都不会压制这次写入；这些是诊断发现，不是新补丁。
- **设置项 0x208C** 是设置管理器的内部条目，不是原始的实时取景标志，也不是具名的菜单设置：
  它位于设置组 0x20（条目 0x8C），类型 9（u32），大小 4，存储指针 `0xA03EB4D0C`，
  默认值 0。通用读取器 `sub_4E9FBDC`（带包装 `sub_4E9D324` 和 `sub_42AEDBC`）读取它。
  固件的名称表（`0x89D63D0` 指针、`0x89D8320` 设置 ID）通过 `0x064A` 把 1002 个具名的
  `eDSID_Setting_*` 条目映射到 ID，其中没有 `0x208C` 的名字，所以无法从中恢复出面向用户的
  菜单标签。它在启动时的角色是具体的：`sub_4C0E7DC` 在内部设置 `0x0003` 的回退路径上
  读取它（当内部 `0x2725` 为零时），与 `FuncReleaseButton`（`0x158D`）组合，
  并把状态 1/2/4 存进一个对象字段。发生变化时，`sub_4E3710C` 更新全局 `0xA03D20EB4`
  并驱动通用的订阅/通知注册表：`sub_4E5FB04` / `sub_4E5FCE4` 启用/禁用 `0xA03D29398`
  列表中的条目 77 和 78（`0x4D`/`0x4E`），以 ID `0x04080001..0x04080004` 通知回调；
  而 `sub_4E5F470` / `sub_4E5F2D0` 在 `0xA03D29328/0xA03D29340/0xA03D29358` 三张列表中
  维护事件 40，并在组合状态变化时通知 `0x04080006`/`0x04080007`。
  UI/菜单谓词（`sub_42449A0`、`sub_44F47F4`、`sub_456588C`）把它当作内部门控来查询。
  它还选择 `sub_4BF0600` 在构建重映射开关快照时应用哪张开关映射表：清零时用
  `0xA0282BAD8`（九个 bank 共 61 项），置位时用 `0xA0282E088`（81 项），之后在开关事件
  对象 `0xA033634B0` 上 post 事件标志 `0x200`。因此在调试器里把存储 `0xA03EB4D0C`
  写成 1 会改变合成的 MENU 键映射（除非直接驱动菜单切换，否则未改动的 menu 键不再打开
  菜单），这更像一个内部布局/能力选择器，而不是一个单纯的实时取景旋钮。
  在启动和测试过的菜单路径中都没有观察到对其存储的写入，`liveview-ready` 垫片也不写它；
  77/78 这两道门对应的产品功能名称仍未恢复。
- **菜单修改在真实关机时保存，或通过显式 DS 事件保存。** 仅修改菜单仍要等固件的保存触发；
  要么关掉机身 MCU 的电源开关（`mcu-keys=power=off`，现在是完整的关机路径），
  要么用 `Z5II_UI_SAVE_DS=1`（DS 任务事件标志 `0x1000`）触发 `sub_4E9CADC(0)` 而不必关闭机器。

这台机器遵循一条规则：没有任何模型认领的访问会让 VM 停下并打印 PC。它从不返回编造的值。
`-action shutdown=pause` 把这种停止变成暂停，保留最后一帧和 QMP。

## 构建

```sh
git clone --depth 1 --branch v10.2.4 https://gitlab.com/qemu-project/qemu.git qemu-z5ii
cd qemu-z5ii
git switch -c nikon-z5ii
git am /path/to/z5ii-qemu/patches/*.patch
./configure --target-list=aarch64-softmmu --enable-plugins --disable-pvg --disable-docs --disable-werror
ninja -C build qemu-system-aarch64
```

标签 `v10.2.4` 对应上游提交 `3e0bcba1ca7d`。88 个补丁的系列可以用上面的命令构建。

`--disable-pvg` 是为了在 SDK 里已没有 `PGTask_t` 的系统（macOS 27）上避开 QEMU 10.2.4 的
Apple 图形设备；本机器不使用该设备。共享源码树需要 glib、pixman、libfdt（dtc）、
libjpeg（jpeg-turbo），以及为继承的 Wave5 编码器模型准备的 x264/x265。在 macOS 上：
`brew install glib pixman jpeg-turbo dtc x264 x265 meson ninja pkg-config`。

## 固件

机器是针对下面的 Z5II 固件文件点亮的。它们不随仓库提供。用哈希核对你手上的文件；
同一份列表也在 `SHA256SUMS` 里，所以在存放它们的目录下 `sha256sum -c SHA256SUMS`
（或 `shasum -a 256 -c SHA256SUMS`）即可：

```
d6280b2678ec68883189520ebfb24e03f1371a5b44303c015d9ae5a5d556c44c  eg2270_0120i0.bi
59be11e23d53025c3fb1e5c6471b09911894effa061313aaa06627ed89f350ae  li2270_0120i0.bi
f768b7ef0a6150ab93a97738b664f7de2ef58475b00c6b948f7cb0b566a02908  vr2270_010000.bi
171f180a5eec1be3176b63d78c4d05dee2f3f0d82d2ddc7d60e78e75c05c02be  ex2270_010000.bi
7adff76278e0a0f1fc1489b348255b1cae41f963407119cb1e427b17c2f606df  LOADER
809515c1a28b339b284c751663190135dcb6df778345f581a5f7c9c6ea8c054e  _tpj01_0210.bin
```

| 文件 | 是什么 | 机器如何使用它 |
| --- | --- | --- |
| `eg2270_0120i0.bi` | EXPEED 的 RTOS 镜像 | `-bios` |
| `li2270_0120i0.bi` | Linux 组件（内核、两份设备树、initramfs） | `li-image=`、NAND 预置，以及 `snor_user_build.py` |
| `vr2270_010000.bi` | 固件套件的其余组件 | `snor_user_build.py` |
| `ex2270_010000.bi` | 机身 MCU 的闪存镜像 | `mcu-image=` |
| `LOADER` | 镜像下方 0x160000 字节的 loader 带 | `loader=` |
| `_tpj01_0210.bin` | 固件套件的 `tpj` 组件 | `snor_user_build.py` |

### 需要你自己生成的输入

- **合成 SNOR_USER**（`snor-user=`）。Z5II RTOS 从这个 0x2680000 字节的窗口读取 Linux 成员。
  用你的固件文件构建点亮镜像、清掉对象 34 的循环计数、设置 Z5II 传感器版本字段：

  ```sh
  python3 z5ii-tools/snor_user_build.py --li li2270_0120i0.bi \
      --tpj _tpj01_0210.bin --vr vr2270_010000.bi --out snor_user_raw.bin
  # snor_user_raw.bin sha256: c713102775d642963021c9db210711827b9d1f40f1a2b831bf137b528923111f
  python3 z5ii-tools/snor_user_param_fix.py snor_user_raw.bin snor_user_tmp.bin
  # snor_user_tmp.bin sha256: 4ed9e05fc577d5b231f90c237f400812cbf14d572a905bdaf9967fb8ffd2158d
  python3 z5ii-tools/snor_user_sensor_version.py snor_user_tmp.bin snor_user_ver.bin
  # snor_user_ver.bin sha256: c2bb60bd282f6e4e0fd0ef5024913ee79682f77b027460f3b5c3e32fc65f4050
  python3 z5ii-tools/snor_user_sensor_tables.py snor_user_ver.bin snor_user.bin
  # snor_user.bin     sha256: a3a60f1bb193b229445f872b577bd80c1ad541b01867f233a28ac15c39773af4
  python3 z5ii-tools/snor_user_record.py snor_user.bin snor_user_rec.bin
  # snor_user_rec.bin sha256: f1c3f5107ce51af365b9cd28127d0774c1852bc0fe2d9c1b62e267b6ec93117e
  ```

  构建器布好 ENDM 子分区哨兵，把 `_tpj01_0210.bin` 放在 0x462e0000、`vr` 放在 0x46300000、
  内核放在 0x46400000、选定的设备树放在 0x469e0000、initramfs 放在 0x46a00000。
  参数修复现在施加五项声明式的合成解锁：把 `0x462edb2c..0x462edb37` 的 12 字节清零
  （不这样做，RTOS 的配置构建器会把 `0xffffffff` 当作循环计数并冲掉 DRAM）；
  把 `0x462ebd20` 处 `tpj` 资源 31 的 `+0x120` 从 `0xffffffff` 改成 1
  （否则 CAPSEQ 超时完成永远不会到来，正常关机会卡住）；把 `0x46300100..0x463001ff`
  处 0x100 字节的 `vr` 载荷块清零（保留这些不透明字节时 RTOS 能启动，
  但正常启动的实时取景产出 0 帧）；在 `0x4630043c`（`vr` 资源 0x44 的 `+0x3C`）写入
  7100，即以 10 µs 为单位的 CAPTG C5A 阶段时长，没有它固件的 CH+ 握手永远不会闭合；
  把 `0x462ebc2c` 处 `tpj` 资源 31 的 `+0x2C` 从 0x10101010 填值清成 0
  （CAPSEQ 经 `*(0xA03D159A8)` 读的 CH+ 计划字，没有它 CAPSEQ 的 5/19 状态稳定不下来）。
  传感器版本修复在记录 0x63 `+0x117014` 写入 `11 00`，
  与运行时 `0x41146D70` 处的 Z5II 检查一致（Z 6III 的 `+0x117ab4` 字段这个固件不读），
  并清掉捕获路径的错误对话框。`snor_user_sensor_tables.py` 填入最小的记录 0x63
  实时取景表（`+0x10EAB0` 处的选择器字节全部指向 `+0x10EAD0` 的条目 1，大小 1024，
  模式 0）；当该选择器为零时，运行时 `0x41147D88` 处的实时取景配置读取器会出错。
  `snor_user_record.py` 写入 SNOR 设置存储记录 0x10（0x45e00000 与 0x461e0000 两个 bank，
  154 块，block 2..7 带释放设置、block 10 是 `DSC\0` 组）和记录 0x57（0x46c20000，
  0x317f0 字节），两者都会被固件加载器在 `sub_4EA10CC` 里校验；没有记录 0x57 整条
  设置记录都会被拒绝，`A03D34710` 一直是 0。声明字段设置 release_category=1、
  selftimer_flag=0、continuous_submode=2（block 2..7 六份都写）、RawAdBits=0、
  SilentPhotography=1。一份来自相机的真实单机 SNOR_USER 转储可以替换这个合成镜像。
  每次运行用各自的副本：在 `snor-user-save=on`（默认）下，固件的设置日志写入会回写到这个文件。

- **NAND 镜像**（`nand=`）。固件用自己的代码把 LI 容器写进 ANAND 卷 0：

  ```sh
  FW=/path/to/z5ii-fw
  python3 z5ii-tools/nand_provision.py --qemu build/qemu-system-aarch64 \
      --eg "$FW/eg2270_0120i0.bi" --loader "$FW/LOADER" \
      --mcu-image "$FW/ex2270_010000.bi" --snor-user "$FW/snor_user.bin" \
      --li "$FW/li2270_0120i0.bi" --nand "$FW/nand.img"
  ```

  固件运行期间会写 NAND，所以每次运行用一份副本。脚本把写入的哈希和单元记录在
  `nand.img.json` 里。

## 运行

```sh
FW=/path/to/z5ii-fw
cp "$FW/nand.img" "$FW/run-nand.img"
build/qemu-system-aarch64 -name z5ii \
  -machine "nikon-z63,loader=$FW/LOADER,mcu-image=$FW/ex2270_010000.bi,snor-user=$FW/snor_user.bin,nand=$FW/run-nand.img,mcu-wires=B14=a3:2+E3=a3:3+D12=a4:3+G6=a4:7+F4=a3:12+D7=a3:7,scanout-dump=frame.ppm" \
  -cpu cortex-a53 -smp 4,maxcpus=5 -bios "$FW/eg2270_0120i0.bi" \
  -serial file:serial.log -display none
```

- 使用 `mcu-image=` 时必须 `-smp 4,maxcpus=5`，因为 M4 是第五个 CPU。
- Z5II 上不需要 `li-image=`/`cpu3-entry=`：RTOS 自己释放 CPU3，机器在 CPU3 等待
  GPIO bank 4 bit 0 期间对 boot-ROM 的 dtb/PPI 做修补。旧的替身仍保留给更早的启动方式。
- 串口日志包含 RTOS 异常报告器和 Linux 启动日志，以 BusyBox shell 横幅结束。
  正常启动会自己到达 APPLV 菜单和实时取景路径；可选的 `liveview-ready=on` 垫片默认关闭
  （补丁 `0074`）。
- `scanout-dump=` 大约每秒把屏幕写成一个 PPM。
- `power-off=shutdown` 是默认值：`mcu-keys=power=off` 跑完固件完整的保存/RAMDMP/WaitShutdown
  路径并放开电源保持线，之后 QEMU 退出。用 `,power-off=continue` 让 VM 保持运行以便检查。
- SNOR_USER 回写默认开启（`snor-user-save=on`）；加 `,snor-user-save=off` 可保持
  `snor-user=` 镜像不变。
- `qemu-system-aarch64 -machine nikon-z63,help` 列出每个机器选项及其说明。

### 驱动相机

`z5ii-tools/z5ii_qemu_ui.py` 启动机器，等待 Linux shell 横幅，可选地运行固件自己的
APPLV MENU 路径，并通过固件的 MCU family2 route2 处理器 `0x40ff69c8` 敲击按键。
每次敲击都是确定性的：它按住合成按键，直到固件的某个按键解码调用运行
（APPLV 的按键读取，以及共享应用按键读取 `sub_42A8108` 的每一个调用者，
覆盖 APPMENU 和其他应用/对话框屏幕），等同一线程回到空闲后再放开。

```sh
cd qemu-z5ii
Z5II_FW="$FW" Z5II_UI_NATURAL=1 Z5II_UI_SEQ=menu \
    python3 z5ii-tools/z5ii_qemu_ui.py
```

截图写成 `<Z5II_UI_OUT>_00_base.ppm` 和 `<Z5II_UI_OUT>_NN_<key>.ppm`
（装了 Pillow 时还有 `.png`）。不加 `Z5II_UI_NATURAL=1` 时，工具改为通过 GDB 调用固件自己的
`SCRTRANS` 和应用切换例程来打开菜单。

环境变量：

- `Z5II_FW` —— 固件目录；默认是打好补丁的 QEMU 源码树旁边的 `../z5ii-fw`。
- `Z5II_UI_QEMU` —— QEMU 可执行文件；默认 `<patched tree>/build/qemu-system-aarch64`。
- `Z5II_UI_GDB` —— GDB 可执行文件；默认 `gdb-multiarch`。
- `Z5II_UI_SNOR` / `Z5II_UI_NAND` —— 相对于 `Z5II_FW` 的镜像名（默认 `snor_user.bin`
  和 `nand.img`）。
- `Z5II_UI_SEQ` —— 逗号分隔的按键：`left`、`right`、`up`、`down`、`center`（子菜单/进入）、
  `ok`（确认/切换）、`menu`、`i`。
- `Z5II_UI_OUT` —— 输出前缀（默认 `/tmp/z5ui`）。
- `Z5II_UI_PORT` —— GDB stub 的 TCP 端口（默认 `12449`）。
- `Z5II_UI_MACHINE_EXTRA` —— 追加到 `-machine` 参数后面的文本。
- `Z5II_UI_SAVE_DS=1` —— 按键序列结束后，触发固件 DS 任务的设置保存事件（事件标志 `0x1000`）
  并等待 `Z5II_UI_SAVE_WAIT` 秒（默认 12）。在 `snor-user-save=on` 下，这会把设置记录和
  掉电 RAM 转储写进 SNOR_USER 镜像。
- `Z5II_UI_DEBUG=1` —— 显示 GDB 输出。

从本仓库的副本运行时，把 `Z5II_FW` 和 `Z5II_UI_QEMU` 设为固件目录和打补丁源码树里的
可执行文件即可。

真实 MCU 按键路径使用机器的 `mcu-keys` 属性而不是 GDB 注射。支持的 Z5II 键名有
`menu`、`ok`、`i`、`disp`、`play`、`up`、`down`、`left`、`right`、`release-mode`、
`ss-center`、`delete`、`zoom-in`、`zoom-out`、`exp-comp`、`iso`、`picture-control`、
`movie`、`fn`、`fn2`、`half`、`full`（同时按住 `half`）、`af-on`、`fn-v` 和 `af-on-vpos`；
`ss-up`/`ss-down`/`ss-left`/`ss-right` 和 `illuminate` 是空操作。例如在 `-machine` 字符串里
加 `,mcu-keys=menu` 可在启动时按住 MENU，或者发送 QMP `qom-set /machine mcu-keys menu`
再 `qom-set /machine mcu-keys ""` 在运行时按下并释放。

菜单设置在重启后保留（示例，双格式录制 PB 插槽）：

```sh
cp snor_user.bin persist_snor.bin
cp nand.img persist_nand.img
Z5II_FW="$FW" Z5II_UI_NATURAL=1 Z5II_UI_SNOR=persist_snor.bin \
  Z5II_UI_NAND=persist_nand.img Z5II_UI_OUT=/tmp/z5persist \
  Z5II_UI_SEQ=menu,left,down,down,down,right,down,down,down,down,right,down,ok \
  Z5II_UI_SAVE_DS=1 python3 z5ii-tools/z5ii_qemu_ui.py
# 用同一份 SNOR_USER 镜像重启，并导航回那一行：
Z5II_FW="$FW" Z5II_UI_NATURAL=1 Z5II_UI_SNOR=persist_snor.bin \
  Z5II_UI_NAND=persist_nand.img Z5II_UI_OUT=/tmp/z5verify \
  Z5II_UI_SEQ=menu,left,down,down,down,right,down,down,down,down \
  python3 z5ii-tools/z5ii_qemu_ui.py
# /tmp/z5verify_10_down.png 现在显示 Dual-format recording PB slot [2]。
```

### 实时取景管线检查

`z5ii-tools/z5ii_liveview.py` 启动真实的 RTOS CPU3 交接路径，并断言 z9lab 原始管线在
正常启动下产出了帧，全程不接 GDB：

```sh
cp snor_user.bin lv_snor.bin
cp nand.img lv_nand.img
Z5II_FW="$FW" Z5II_LIVEVIEW_SNOR=lv_snor.bin Z5II_LIVEVIEW_NAND=lv_nand.img \
    python3 z5ii-tools/z5ii_liveview.py
```

一次成功的正常启动会打印 `frames=...`（用上面的合成 `snor_user.bin` 验证过：115 帧、
`rejects=0`、28 个批次）和三路输出平面（`640x480` NV12、`1280x852` NV12、`1920x1080` NV16）。
如果 `bars.raw` 不存在，工具会写一个合成的 `NZ9RAW1` 测试图；`snor-user-save=off`
保持 SNOR 镜像不变。设置 `Z5II_LIVEVIEW_DRIVE=1` 可选地运行较旧的确定性 GDB 事件序列
（`sub_4E11E74` 事件位、`sub_4EC731C` 捕获初始化，以及 `0x40C2BE2C` 处的 event1508 驱动使能）；
该序列现在使用 QMP `stop`/`cont` 加 GDB 寄存器写入，取代了不可靠的空闲断点竞态。

## 补丁内部

- `hw/arm/nikon-z63.c` 是板级文件；其余设备模型都是它旁边的头文件：`nikon-z63-*.h`
  （MCU 链路、STM32、显示、GFX、NAND、NOR、I2C、触摸、存储等）。机器名和共享设备模型
  沿用了 Z 6III 源码树里的 `z63`/`nikon-z63` 名字。
- Z5II 补丁 `0062` 处理启动头 ID 字节、扩展的 TOP 块、`0x17b00000`/`0x17b80000` 处的
  两个额外 SD 主机带、SDIO 首页和四个 SD PHY 配置块。
- 补丁 `0063` 加入 SNOR_USER 的 Linux 交接布局和 I2C bank 3 的触摸路由。
  补丁 `0064` 在 CPU3 交接前修补 RTOS 加载的设备树。补丁 `0065` 把捕获同步替身
  挂到真实机身 MCU 上。
- 补丁 `0066` 给显示单元 1 输出 1 自己的 `DISP_1B` 中断线和 `+0x1280` 命令字。
  补丁 `0067` 加入 `liveview-ready` 机器属性及其一次性的 UART 横幅钩子（五个值；
  设置项 `0x208C` 留给固件自己清零初始化）。
- 补丁 `0068` 加入 `z5ii-tools/`，包括针对记录 0x63 `+0x117014` 的 `snor_user_sensor_version.py`。
- 补丁 `0069` 加入 `snor-user-save` 属性，并把完成的 NOR 擦除/编程范围回写到 SNOR_USER
  镜像文件，这样固件的设置日志和掉电 RAM 转储能在 QEMU 退出后保留。
- 补丁 `0070` 加入最小的记录 0x63 传感器表工具和 `z5ii_liveview.py`，在 `z63_ramdmp_load`
  里让 Z5II 的掉电寄存器转储加载 PC `0x40c07cb4` 与 Z 6III 的 `0x40c07914` 一起被接受，
  并加入 `Z5II_UI_SAVE_DS=1` 来触发固件 DS 的设置保存事件。
- 补丁 `0071` 加入 Z5II 的 `ex2270` 键盘映射：直连 GPIO 按键和 5x6 低有效 GPIO 矩阵
  （行选择 `PF2..PF6`，列 `PF7..PF12`）在选中 `ex2270` 镜像时接到建模的 STM32 引脚上，
  于是真实机身 MCU 扫描它们并发出 family2 kind 1 按键报告。
- 补丁 `0072` 让 RTOS 通过自己的邮箱/蹦床路径释放 CPU3：在 CPU3 等待 GPIO bank 4 bit 0 时，
  机器修补 RTOS 加载的 dtb 并把 CPU3 的 PPI 移到非安全侧，完成正常的 Linux 交接、
  loader 任务和完整的 `power=off` 关机/掉电路径。
- 补丁 `0073` 更新 `z5ii_liveview.py` 以检查正常启动的实时取景路径（可选 QMP stop/GDB 驱动），
  并把 `tpj` CAPSEQ 和 `vr` 载荷的解锁加进 `snor_user_param_fix.py`。
- 补丁 `0074` 把声明式的 `liveview-ready` 垫片改为默认关闭，因为正常启动已经能不经它
  到达 APPLV 菜单/实时取景路径。
- 补丁 `0075` 把 `z5ii_qemu_ui.py` 移到 RTOS CPU3 交接路径上，使用 `liveview-ready=off`
  和 `power-off=continue`。
- 补丁 `0076` 建模 `+0xb4` 处的 SDIO 厂商状态握手（在 `+0x58` bit 0 置起后低六位返回 `0x11`），
  并在未插卡时保持低有效的第二插槽卡检测引脚为高。
- 补丁 `0077` 为回放 GFX 提交 `0x4604a001`（格式 `0x71`/`0x72`）实现绘制到 YUV 目标的
  黑 alpha 绘制路径，把零源 alpha 的情况委托给实测得到的零绘制路径。
- 补丁 `0078` 为 Z5II 的 front 模式 2→3 静帧拍摄序列（它从不写源位图 `0x200`）加入
  `primary-d980-source-bit0-model`，在 `z5ii_liveview.py` 里启用它，并在 150c 控制跟踪里
  加入 CPU/PC。
- 补丁 `0079` 通过矩阵第 3 行第 0 列（键 id `0x2e`）驱动 ex2270 的照片/视频拨杆，
  为 1920x1080 接受 Z5II 120 视频作业的备用内部平面基址 `0xe000e100`，并加入可选启用的
  `primary-d980-burst-model` CH+ 诊断节拍模型。该模型读取固件的释放计划字段
  `0xA03D20628/0xA03D2062C`，在精确的 71/89 ms 虚拟 `due_ns` 网格上产出 31/34 帧；
  固件原生的 `engine150c 0x7f1f` 链路仍未解决（定时器环 `0xA04786C60`
  并不是硬件队列，见上面的诊断段）。
- 补丁 `0080` 为 SD 插槽 1（`0x17820000` 处的 `F_SDH30`、`EXS +0x000C` bit 0 低有效 CD、
  NoC Group 12 DRAM 平铺）加入 `-machine sd-card=<path>`，后端是 QEMU 的 `TYPE_SD_CARD`
  （`SDBus`），支持 SDHCI 3.0 PIO/SDMA/32 位 ADMA2 传输、Z5II 的 `ACMD51` 空 FIFO 容忍
  （`0x4029bf0c..0x4029bf38`）以及符合 SD 规范的大端 `ACMD22`（`0x4029becc`）。
  由 [@skyworldp](https://github.com/skyworldp) 贡献。
- 补丁 `0081` 修复 Z5II 的竖屏 op-2 扫描输出映射（960x1280 到 1280x960，单位步长 2048/-2048），
  把 I2C bank 3 地址 `0x48` 拆成一个最小的双寄存器 12 位环境温度替身，而不是别名到
  `0x38` 的触摸控制器，在合成 MCU 对端 GPIO 读取路径上组合 `z63_gpio_board_inputs()`
  以保留插槽 2 卡检测等板级输入，并把 `0x0A034363E2` 处的单字节 APPLV 标志按一个字节写入。
  由 [@ye602a](https://github.com/ye602a) 贡献。
- 补丁 `0082` 改进合成 MCU 对端的按键传输：握手节拍从 50 us 改为 5 ms，仅当客户机 EXTI
  已武装而没有串行时钟时，才以 50 ms 间隔重试 RX 边沿最多八次，加入 `center`/`i` 键码，
  按键报告使用 route 2 并带 `key[15] = 6` 以匹配 `z5ii_qemu_ui.py`。
  由 [@ye602a](https://github.com/ye602a) 贡献。
- 补丁 `0083` 加入可选启用的 `primary-d980-native-burst-model`：在
  `primary-d980-single-frame-model` 开启时，只要 engine150c 单元 `0x4000` 活动且没有
  已武装的请求，每次 event1508 通道 0 的 front 模式 2→3 都会清除 `primary_d980_pending`
  并武装一个新帧，在 `primary-d980-state` 里计为 `native_rearms`。它默认关闭，
  所以补丁 `0078`/`0079` 的单帧行为不变。
- 补丁 `0084` 加入可选启用的 `event1508-front-slot-model`：对 event1508 front 通道的
  模式 3 写入在一个定时周期之后完成，方式是在 `0x15080048` 里置起该槽的 pending 位
  （`Z9_1508_FRONT_SLOT arm/complete`，在 `event1508-channel-state` 里计数）。
  `event1508-front-slot-channels` 默认为 `11`（槽 9，即 CAPTG 的 C5E 握手）；固件在启动期间
  也会武装的其他槽保持排除，因为在启动时完成它们会让启动脱轨。需要 `event1508-channel-model`。
- 补丁 `0085` 让 `z5ii_liveview.py` 从 `Z5II_LIVEVIEW_PROPS`（`;` 分隔）追加额外的
  `z9-capture-props` 项，这样 `0083` 和 `0084` 的可选模型无需改脚本就能启用。
- 补丁 `0086` 给 `snor_user_param_fix.py` 增加第四项声明式解锁：`vr` 资源 0x44 的
  `+0x3C`（SNOR `0x98043c`）变为 7100，即 CAPTG 的 C5A 阶段时长。生成的 `snor_user.bin`
  与之前的镜像只差这 4 个字节。
- 补丁 `0089` 将 I2C bank 3 地址 `0x38`（`EyeSensorDeviceS` 取景器眼传感器）从 `i2c_to_touch[]`
  拆出为最小的 `DECLARED` 寄存器组替身，使触摸路由严格保留在 bank 0 `0x55`，并在
  `z63_gpio_write()` 中同时监听 GPIO port 9 bit 15（`0x8C`）和 bit 13（`0x8A`，已在 Z5II 实机
  确认的板级触摸复位脚）。由 [@ye602a](https://github.com/ye602a) 贡献。
- 补丁 `0090` 加入上面诊断段所述的可选 `primary-d980-keepalive-model`（默认关闭），
  以及 `z5ii-tools/chplus_probes/` 下的探针 `capmap144.py`（ring 读写监视）、
  `capmap146.py`（第 3 帧后的定时器事件注入）、`capmap149.py` 和 `capmap150.py`。
- 补丁 `0091` 扩展可选的 `event1508-front-slot-model`（`0084`）：单次完成现在在
  客户机 C58（`0xA03D14C58`）仍为 0 时挂起（C58 紧随 CAPTG 进入状态 19 后置起），
  每毫秒轮询（上限 5000 次；`Z9_1508_FRONT_SLOT hold` 在第 1 次和每 100 次打印）。
  这消除了槽 9 完成与固件初始化之间的竞争（约十次运行一次会把 CH+ 停在两帧，
  SEQ=5，SUB=0x13）。在 `z5ii-tools/chplus_probes/` 加入零 poke 重复回归探针
  `capmap151.py`。
- 补丁 `0092` 泛化 `nikon-z63-gfx.h` 中 FIFO B op 2 的旋转层提交：当 `vstep > 0`、
  `hstep < 0` 且 `p[7] == (tw - 1) * (-hstep)` 时按旋转映射重采样，而不是因未知
  步进方向停机。真实出厂 SNOR dump 会让固件在启动时发出这种缩放旋转提交
  （`480x720 -> 1024x682`、`vstep=1441`、`hstep=-1440`）；原来的单位步进
  `960x1280 -> 1280x960` 竖屏分支仍然匹配。
- 补丁 `0093` 补上 `0091` 在 D980 有限输入持有 channel 0 时的死锁：捕获期间
  `event_timing_expire` 不再置起 channel 0 pending 位；若最后一个 D980 帧边界
  刚好落在 CAPTG 进入状态 0x13 之前，channel 0 回调的 `0x2010005` 事件不再运行，
  C58 一直为 0，槽 9 挂起在两帧后超时（SEQ=5，SUB=0x13）。在挂起且 CAPTG 状态
  为 0x13 期间，`0093` 若发现 channel 0 pending 为空就每 33 ms 置起一次（仍受
  5000 次上限约束；`Z9_1508_FRONT_SLOT nudge`）。完整真实 bank12 + 真实
  resource 0x44 镜像 5/5 次达到 5 帧；完整真实 SNOR + 合成 record 0x10 2/2 次
  达到 4 帧；合成 `capmap151` 与合成+真实资源回归仍然无需 nudge 达到 5 帧。
- 补丁 `0094` 在引擎停止后完成一个已被接受的 native-burst D980 输入：在打开
  `primary-d980-native-burst-model` 且未开 keepalive 时，若 unit 0x4000 active
  期间接受 front 2->3，会 arm 一个 33 ms 输入，但旧 `primary_d980_single_tick`
  在引擎 150c 先于 tick 停止时会把它取消，导致第 4 帧成为 33 ms 竞态（真实
  SNOR + 合成 record 0x10 四次运行只有两次完成第 4 帧）。补丁 `0094` 在首个
  native 帧之后不再因随后引擎停止取消已 arm 输入（reset 仍取消）。
- 补丁 `0095` 在引擎停止后保持 native-burst cleanup 窗口：时间戳日志显示合成
  镜像约 38.68 s 停掉 unit 0x4000，而固件收尾在约 38.86 s 与 38.90 s 才写两组
  通道 0 front 2->3（晚 176–217 ms），旧 active 门控把它们都丢掉。补丁 `0095`
  在 native-burst 引擎停清掉 0x4000 后记录 300 ms 有界 cleanup 窗口，并让 D980
  的 arm/source_ready/receive 在该窗口内视为 active。开启 `0095` 后合成基线无
  keepalive 达到 5 帧（`SEQ=8`、`SUB=0xD`、`TG=5`）；真实 SNOR + 合成 record
  0x10 无 keepalive 达到 4–5 帧；完整真实 SNOR（生效字段修改）无 keepalive
  达到 5 帧；keepalive 仍达到 5 帧。
- 提交信息里带着每个建模行为背后的固件地址。任何硬件可能提出异议的断言在源码里都标有
  `DECLARED`。

| 补丁 | 主题 |
| --- | --- |
| 0001-0061 | 共享的 `nikon-z63`（Z 6III）机器、设备与工具 |
| 0062 | Z5II：启动点亮——TOP 块、双 SD 主机与 SD PHY 块 |
| 0063 | Z5II：从 SNOR_USER 交接 Linux；I2C bank 3 上的触摸 |
| 0064 | Z5II：在 CPU3 交接前修补 RTOS 加载的设备树 |
| 0065 | Z5II：捕获同步替身配合真实机身 MCU |
| 0066 | Z5II：显示单元 1 输出 1 拥有自己的中断和命令字 |
| 0067 | Z5II：用于 APPLV MENU 路径的声明式 liveview-ready 状态 |
| 0068 | Z5II 工具：UI 驱动、输入预置和传感器版本修复 |
| 0069 | Z5II：把 SNOR_USER 设置日志的修改回写到镜像文件 |
| 0070 | Z5II：实时取景传感器表、掉电转储 PC 和保存工具 |
| 0071 | Z5II：驱动 ex2270 MCU 按键矩阵和直连 GPIO 按钮 |
| 0072 | Z5II：通过 RTOS 交接启动 CPU3，并完成正常关机 |
| 0073 | Z5II：正常启动实时取景检查以及 TPJ/VR SNOR 解锁 |
| 0074 | Z5II：默认关闭声明式的 liveview-ready 垫片 |
| 0075 | Z5II：在 RTOS CPU3 交接路径上运行 UI 工具 |
| 0076 | Z5II：完成 SD 主机就绪状态和空第二插槽检测 |
| 0077 | Z5II：把黑 alpha 回放路径绘制到 YUV 目标 |
| 0078 | Z5II：在 front 模式 2 到 3 时武装静帧拍摄帧 |
| 0079 | Z5II：照片/视频拨杆、1080p 视频平面和 D980 连拍模型 |
| 0080 | Z5II：插槽 1 SDHCI 3.0 / ADMA2 / SDBus 卡后端（`-machine sd-card=`） |
| 0081 | Z5II：修复竖屏 op-2 扫描输出、I2C 温度传感器、GPIO 板级输入和 1 字节 APPLV 标志 |
| 0082 | Z5II：改进合成 MCU 按键传输节拍、键码和 RX 边沿重试 |
| 0083 | Z5II：每次固件 front 模式 2 到 3 时重新武装 D980 写入器（可选启用） |
| 0084 | Z5II：为 CAPTG 握手完成 event1508 front 槽的单次触发 |
| 0085 | Z5II 工具：用 Z5II_LIVEVIEW_PROPS 追加额外的 z9-capture-props |
| 0086 | Z5II 工具：为 CAPTG 的 C5A 标志声明 vr 资源 0x44 的阶段时长 |
| 0087 | Z5II 工具：SNOR 设置存储记录写入、TPJ p2c 解锁、声明式设置 |
| 0088 | Z5II 工具：零 poke CH+ 回归探针（capmap125）与 open item 修正 |
| 0089 | Z5II：拆分 I2C bank 3 0x38 眼传感器并支持 0x8A 触摸复位脚 |
| 0090 | Z5II：引擎停止后保持原生 D980 连拍武装（可选启用） |
| 0091 | Z5II：把 event1508 front 槽完成挂起至 CAPTG 握手状态就绪 |
| 0092 | Z5II：支持缩放旋转的 GFX op 2 层提交 |
| 0093 | Z5II：槽 9 等待 C58 时保持 channel0 帧边界 |
| 0094 | Z5II：在引擎停止时完成已接受的 native-burst D980 帧 |
| 0095 | Z5II：在引擎停止后保持 native-burst cleanup 窗口 |

## 致谢

这台机器建立在以下几个开源项目及其贡献者的工作之上：

- **QEMU**（<https://gitlab.com/qemu-project/qemu>）及其贡献者，提供了模拟器和本补丁系列
  所基于的 v10.2.4 版本。
- **WonderLantern** 的 **z63-qemu**（<https://github.com/WonderLantern/z63-qemu>），
  其共享的 `nikon-z63` 机器和设备模型构成了补丁 0001–0061 的基础；以及 **z9-qemu** 和
  **zr-qemu**（<https://github.com/WonderLantern/zr-qemu>），其捕获和录制模型被带进共享源码树。
- **LibRaw**（<https://github.com/LibRaw/LibRaw>），其 Nikon RAW 格式笔记为继承的解码器模型
  提供了参考。
- 早期的 Z5II 逆向与点亮笔记，提供了固件地址图和 Z5II 工具的起始版本。

感谢他们提供的算力。

- **FlintyLemming** 提供 DeepSeek 算力支持。
- **exusiai-arc** 提供 GLM 算力支持。

## 许可证

贡献到本仓库的补丁和工具以 GNU General Public License version 2 或（由你选择）任何更新版本
授权（GPL-2.0-or-later）。共享的 Z 6III 基础补丁保留其原作者署名和声明。
QEMU 本身保留其上游许可；见 `COPYING` 及其源文件中的许可声明。这里不授权也不分发任何相机固件。
