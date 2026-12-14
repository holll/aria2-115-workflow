# aria2-115-workflow V1.1.1

面向斐讯 N1（ARM64 / Armbian Debian 12 / Python 3.11），仅 Python 标准库 + SQLite + systemd + 115driver。只支持 HTTP/HTTPS 单文件任务，不支持 BT、多文件任务或目录上传。请只传输有权保存的文件。

## GitHub 在线安装与升级

公开仓库发布后，服务器不需要 Git 或 GitHub 账号。只需 root、curl、Python 3.11+；预先安装并配置 Aria2。建议先下载脚本、查看内容、执行预检：

```bash
curl -fsSL https://raw.githubusercontent.com/holll/aria2-115-workflow/main/bootstrap.sh -o /tmp/aria2-115-install.sh
bash /tmp/aria2-115-install.sh --dry-run
bash /tmp/aria2-115-install.sh
```

指定固定版本（推荐用于生产环境）：

```bash
bash /tmp/aria2-115-install.sh --version v1.1.1
```

单行快捷安装（仅在信任仓库及发布者时使用）：

```bash
curl -fsSL https://raw.githubusercontent.com/holll/aria2-115-workflow/main/bootstrap.sh -o /tmp/aria2-115-install.sh && bash /tmp/aria2-115-install.sh
```

默认下载 GitHub 最新正式 Release 的完整安装包与 SHA256 校验文件，再执行原有安装器。校验失败、下载失败均停止，不修改服务器；下载临时目录自动清除。校验文件与压缩包同源，能发现下载损坏，但不是独立的数字签名。在线 `--dry-run` 仍会下载发布包，但不会修改服务/配置/队列。安装和升级保留正式配置、环境变量、SQLite 队列以及已有 115driver。升级后默认不重启已有服务；待上传空闲后重启。

### 仓库维护

从干净的仓库源码创建 GitHub 公共仓库，不上传 /etc、/var/lib 中的任何运行时配置、Cookie、Token 或数据库。GitHub Actions 在推送版本标签时运行模拟测试并发布安装包和 SHA256；也可手动运行 `./make-release.sh` 后上传 dist 中两个文件到对应 Release。源码自带第三方 115driver 许可文本及构建信息；项目自身许可由仓库所有者决定。

## 安装前

- 推荐专用下载目录，例如 /data/downloads（必须真实存在、不是符号链接，不要指向 /）。
- 本版服务、Hook、队列管理默认以 root 运行（符合 root 运行 Aria2 的常见 N1 部署）。先检查 `ps -eo user,args | grep '[a]ria2c'`。如果 Aria2 使用非 root 账号，不要直接安装接入；需统一服务 User、目录和凭据权限后再部署。
- 不允许其他进程改写、替换、移动已入队的本地文件；Aria2 不应覆盖已存在文件。尤其不要允许不可信用户写入下载目录。程序核对 inode、设备号、大小、mtime、ctime 和 SHA1，拒绝符号链接、硬链接、控制文件、越界路径，但普通文件系统无法原子地执行“比较 inode 并 unlink”，不抵抗有写权限的恶意并发修改。
- 115 目标目录应提前创建，尽量专用且不要同时从其他设备改写同名文件。
- 预装 Python 3.11+、systemd 和已配置的 Aria2；不需要 Go、pip、Docker、n8n。安装包内含 ARM64/x86_64 的 115driver，来自原项目审计过的固定上游提交，在交付环境编译并校验 SHA256。安装时本地解包，不访问下载服务器，不覆盖已存在的可执行驱动。
- 上游源码基准：SheltonZhu/115driver commit 35be308463842bf50165f625cae680f47c01a89c (2026-11-27)。仓库：https://github.com/SheltonZhu/115driver
- 已核实 cli/cmd/upload.go, stat.go, ls.go, root.go, cli/internal/output/json.go, printer.go。CLI 为 `115driver --json upload <local_path> <remote_dir>`、`115driver --json stat <remote_path>`、`115driver --json ls <remote_dir> --limit 100 --offset 0`。成功格式为 {"success":true,"data":{...},"code":0}；stat data 的 size 为整数，is_dir 为布尔值，sha1 可省略，file_id 为字符串；ls data 包含 path/files/offset/limit/has_more/next_offset。认证失败进程退出码 2；解析路径失败 3 并不一定表示文件不存在，因此使用完整分页目录查询而不是直接把 3 当成不存在。上传成功 JSON 不代表已校验。上游 >=5GB 自动尝试 multipart，小文件走 OSS，均先尝试快速上传。
- 默认不写入任何真实凭据。root 下执行 `115driver login`、`115driver whoami`，官方默认凭据文件 ~/.115driver/config.toml。已有配置可通过 environment 文件指定 DRIVER115_CONFIG、DRIVER115_PROFILE。不要在命令行传真实 Cookie，不要打开 debug。

## V1.1.1 真正一键安装 / 升级

保留 V1.0.2 一键安装能力，新增可选的 AList 源文件清理。现有 jobs 表和配置原样保留，独立 sources 表自动创建。

### 安装或升级（root）
将压缩包放在 /root 或 /tmp；不要把新压缩包直接解压覆盖运行中的 /opt 程序。

```bash
tar -xzf aria2-115-workflow-v1.1.1.tar.gz
cd aria2-115-workflow
./install.sh
```

同一命令适用于新装和旧版本升级。可先运行 `./install.sh --dry-run`，它通过只读 systemctl 查询服务及 /proc 读取进程参数，预检配置、架构和压缩包完整性；不修改系统文件和服务，不连接 RPC 或网盘。

全新安装可选指定目标：`./install.sh --remote-dir "/影片"`，不传默认 /影片。已存在正式配置时不接受 --remote-dir，避免意外修改已有任务目的地。

默认步骤：
1. 使用 systemctl 查找名称包含 aria2 的服务（排除工作流自己的服务），优先唯一运行实例；从活动进程 /proc/PID/cmdline 的 --conf-path 解析实际配置；停止的服务仅接受简单直接的 ExecStart。若无 --conf-path 则检查 root 默认 ~/.aria2/aria2.conf。复杂 wrapper、多个活动实例、命令行覆盖 dir/secret/port/hook、非 root 服务均停止并提示，避免误配。自定义服务名可使用 --aria2-service my-aria2.service；--aria2-conf 只能指定同一有效文件，不允许强制覆盖实际检测。
2. 从配置读取 dir、rpc-listen-port、rpc-secret，进行配置/目录/权限预检；要求 enable-rpc=true、非空 rpc-secret。若已有工作流下载根目录或 RPC URL 与检测值不一致，停止并要求调整正式配置，避免破坏现有队列。默认 RPC URL 为 loopback 127.0.0.1:6800。已配置其他 Hook 时停止并要求手动链式接入。
3. 检测 115driver：保留已有可执行文件；若默认路径缺少驱动，从 vendor 中选择与本机架构一致的包，核对 SHA256 和 ELF 架构，只读取普通二进制成员，不信任压缩包路径；原子安装、执行 --version 验证。若旧配置指定了自定义驱动路径但文件缺失，需修复路径而非覆盖任意文件。
4. 若 Aria2 正在运行，通过本地 JSON-RPC getGlobalStat 只读验证 RPC Secret，验证失败则停止安装计划，不泄露凭据；如果服务未运行，则同步配置但认证检查待运行后完成。默认将 RPC Secret 同步至 /etc/aria2-115-workflow/environment（0600），替换对应变量，保留其他变量，不打印密钥、不调用 shell source。--keep-rpc-secret 可以跳过同步。
5. 备份、部署文件、幂等追加 Hook，配置已存在且相同则不重复写入。默认仅在 Hook 新增且服务正在运行、RPC 可用、没有活动和等待任务时重启 Aria2 并再次验证 RPC；如果有活动任务或无法检查，保留配置并提示稍后手工重启。检查与重启之间存在短暂竞争，对持续有人提交任务的服务器请使用 --no-restart-aria2。RPC 未开启不自动改变原有网络安全设置。
6. 首次安装自动启动工作流和磁盘检查定时器，强制 dry_run=true、delete_after_verify=false、disk_guard=false。不自动登录115、不自动上传或清理。首次安装完成后登录并确认远端目标目录：

```bash
115driver login
115driver whoami
115-workflow status
```

新装时扫码登录是唯一不可自动化的人为认证步骤；旧凭据继续保留。若已有非默认驱动路径，登录时请使用配置中的实际绝对路径。若启用了额外配置文件/profile，登录应使用相同设置。不要通过命令行传真实 Cookie。

### 升级现有 N1

原有配置及队列原样保留，除自动同步 ARIA2_RPC_SECRET 外不修改环境变量。已有工作流服务默认不重启，不改变启停状态。若需要重新加载配置，等待上传空闲后：
```bash
systemctl restart aria2-115-workflow.service
systemctl restart aria2-115-disk.timer
115-workflow status
```
也可以在确认上传空闲时加 --restart-workflow。已有真实上传/删除配置会保留，重启后可能继续之前已授权的任务。同步 environment 后，磁盘检查 oneshot 下次执行会加载新密钥。磁盘保护开关不自动改变；启用之前确认剩余空间、下载任务及 RPC 状态。

### 可选参数

| 参数 | 用途 |
|---|---|
| --dry-run | 预览，不修改系统、不进行 RPC 或网盘请求 |
| --remote-dir /影片 | 仅首次安装设置远端目录 |
| --aria2-service aria2.service | 手工指定服务 |
| --aria2-conf /etc/aria2/aria2.conf | 要求检测出的有效配置与指定路径一致 |
| --no-restart-aria2 | 不自动重启 Aria2 |
| --no-configure-aria2 | 不添加 Hook |
| --keep-rpc-secret | 不同步 RPC 密钥 |
| --restart-workflow | 显式重启已有工作流服务（空闲时使用） |

--configure-aria2 和 --sync-rpc-secret 为默认行为，保留 V1.0.1 命令兼容性。两项自动接入都不要时同时传 --no-configure-aria2 --keep-rpc-secret，手工设置 Hook 及环境；安装器此时不做自动服务发现。

### 正式配置与备份

- /etc/aria2-115-workflow/config.toml：正式配置，不是 /opt 中的模板。
- /etc/aria2-115-workflow/environment：敏感环境变量，0600。
- /var/lib/aria2-115-workflow/queue.sqlite3：已有队列，不清空、不迁移。
- /var/lib/aria2-115-workflow/install-backups/：私有安装备份，可能含旧 RPC Secret，勿外传。
- aria2-115-workflow.service：上传进程；aria2-115-disk.service：磁盘检查（static 正常）；aria2-115-disk.timer：每 15 秒触发。

文件使用原子替换支持原地安装和重复执行；部署或 daemon-reload 失败尝试恢复已修改文件。启用/启动/重启失败保留已部署文件与备份，修复后重跑；不是完整系统事务。卸载保留驱动、凭据、队列及下载文件。

### 内置驱动来源

`vendor/BUILD.md` 记录源码提交、编译器、构建命令、二进制 SHA256 和许可证信息。官方 v1.3.5 发布版的 upload CLI 尚未使用 >=5GB 自动 multipart 分支，因此本版内置原 V1 审计提交 35be3084 的静态编译版本，保持大文件能力；不是官方发布版二进制。仅对没有可用 115driver 且默认驱动路径缺失的机器安装，不强制更新当前驱动。若只想安装驱动，执行 `./install-driver.sh`（支持 --dry-run）。

### 分阶段上线
1. dry_run=true：下载一个测试文件，通过 `115-workflow list` 和 logs 查看入队以及模拟日志。dry-run 会写入真实队列（保持 pending），但不调用网盘、RPC、通知或删除。
2. 核对队列路径及目标；在确认全部 pending 都是你要上传的文件后，将 dry_run=false、delete_after_verify=false。重启服务后上传并比对 SHA1，保留所有本地文件。状态 verified 为终态。
3. 确认可接受真正删除后，设置 delete_after_verify=true，再重启服务。只影响随后处理的任务；之前 verified 的任务不会因配置改变而被删除。新完成事件/人工确认后重新入队才处理。
4. 可选磁盘保护：打开 Aria2 RPC（仅允许本机访问，设置 RPC 密钥），在 environment 中设 ARIA2_RPC_SECRET；设置 disk_guard=true。15秒定时检查，低于 10GiB 强制暂停活动/等待任务，恢复到 15GiB 后仅自动恢复记录为本工作流暂停的任务。仅适用于专用 Aria2 实例且下载都在同一文件系统。保护为尽力而为，不能保证瞬时写入不超限、不能阻止其他程序写满磁盘；新任务最多等下一次检查才被暂停。磁盘空间阈值请留出足够余量。不要在磁盘保护暂停期间手动再次暂停同一任务（无法区分用户和工作流的暂停原因）。RPC 失败不会触发删除；若在暂停 RPC 成功但记录前断电，则可能需手动恢复。禁用 guard 或卸载前查看 disk-paused 并在 AriaNg 手动恢复相应任务。
5. 可选 MeoW：将已部署的 MeoW 脚本绝对路径配置为 `notify_command=["/usr/local/bin/meow-notify"]`（按你的实际路径）。在 environment 设置该脚本所需昵称环境变量；调用时追加唯一消息参数，通知成功、最终失败、认证异常，以及保留本地的 verified 状态。通知失败不影响主流程。现有 MeoW 脚本无需改动。

## 日常命令
```bash
115-workflow check
115-workflow status
115-workflow list
115-workflow logs
115-workflow pause
115-workflow resume
115-workflow retry 1
115-workflow retry
115-workflow disk-paused
systemctl status aria2-115-workflow.service
```
pause 停止领取后续上传，不中断当前上传；resume 恢复领取。retry 重置失败、等待重试和耗尽重试次数的 cleaning 任务；认证恢复后需要 resume。dry-run 不消耗次数，重复打印模拟日志，可通过 pause 暂停。
如果需要单次处理，先 stop worker，然后 `115-workflow run --once`（默认只处理最多100条到期任务；读取同一配置，实跑时继承当前 shell 凭据环境而非 systemd 环境）。模拟配置可用 `115-workflow --config /path/config.toml run --once`。

## 安全和恢复
- Hook 入队：GID、文件数、绝对路径，文件指纹以及入队时的 remote_dir 一起保存；重复同一事件去重。修改 remote_dir 不会迁移旧任务。
- 串行 worker，SQLite WAL + FULL 同步，进程锁阻止多 worker 并发；重启恢复 uploading，重试前检查远端是否已存在准确匹配。同名异内容或多个同名一律保留本地、不主动覆盖。SHA1 缺失或无效不降级为仅大小校验。验证成功后才进入持久化 cleaning，unlink 后 fsync 父目录，再标记 completed；若中间崩溃且文件已丢失，需再验证远端才标记完成。清理阶段失败耗尽次数显示 cleaning，可手动 retry。
- 上传前计算本地 SHA1（1MiB 分块），上游上传可能再次对文件读盘，属于正常开销。一次上传超时 6 小时，可配置；网络错误退避 60/120/240/480 秒等，上限 3600 秒，5 次失败停止；认证错误全局暂停。
- 不扫描整个下载目录、不上传未确认的半成品。Hook 本身未成功执行（如断电恰在事件之前、数据库不可写）可能遗漏；本版不自动猜测目录中的完成文件。先用 AriaNg 确认下载完成，再手工补入：
```bash
115-workflow enqueue 1234567890abcdef 1 '/data/downloads/已确认完成.mp4'
```
其中 GID 应替换为实际任务 GID，严禁对未知文件调用 enqueue。若需要对已 verified 文件重新入队，可在确认完成后使用一个新的唯一 16 位十六进制标识。队列在 /var/lib/aria2-115-workflow/queue.sqlite3，备份时停止 worker、timer 和入队 Hook，或用 SQLite 在线备份接口。不要手工修改数据库。
- 上游账号认证、OSS、网盘返回内容及 N1 实际 systemd 环境仍需在真实设备上分阶段验证。没有真实凭据、无真实网络上传/删除。

## 卸载
先删除/恢复你的 Hook 设置，重启 Aria2，手动恢复磁盘保护暂停任务。执行 `sudo ./uninstall.sh --confirmed`。保留队列、配置、凭据和下载文件，不卸载 115driver。重新安装会恢复旧队列和配置；请在重装前检查旧配置是否允许实际上传/删除。

## 自测
```bash
python3 -m unittest discover -s tests -v
bash -n install.sh uninstall.sh install-driver.sh hook.sh launcher.sh
```
测试仅在 Python TemporaryDirectory 创建合成文件、模拟安装目录和模拟远端，全部 RPC/网盘操作由 mock RPC / fake_driver 替代，systemctl 使用模拟，不发送真实通知。测试还校验两架构内置驱动包并在 x86_64 环境实际执行新安装二进制 --version；ARM64 原生执行待 N1 验证。TEST-RESULTS.txt 为交付时测试记录。

参考：
- https://aria2.github.io/manual/en/html/aria2c.html#event-hook
- https://aria2.github.io/manual/en/html/aria2c.html#rpc-interface
- https://github.com/SheltonZhu/115driver/tree/35be308463842bf50165f625cae680f47c01a89c

## V1.1.1：上传后清理 AList/PikPak 原始下载文件

本功能删除的是 Aria2 下载链接指向的 **AList 源文件**，不是 115 目标文件。
AList API 使用 POST /api/fs/list、/api/fs/get、/api/fs/remove，Authorization 为 AList token，remove 请求 JSON 为 `{"dir":"/源目录","names":["文件名"]}`。只有应用层 code=200 才视为 API 成功；另用刷新目录列表核实源路径已经不存在。参考：
- https://alistgo.com/guide/api/fs.html
- https://doc.oplist.org/guide/api/fs
- https://aria2.github.io/manual/en/html/aria2c.html#aria2.tellStatus

### 启用（默认关闭，仅授权自己的暂存目录）

在 N1 上编辑 **/etc/aria2-115-workflow/config.toml**，不是 /opt 模板。已有同名键则修改，不要重复追加：

```toml
# 保留你原来的 remote_dir 和其他设置
dry_run = false
delete_after_verify = true
source_delete_after_verify = true
source_alist_url = "https://alist.example.com"
source_allowed_roots = ["/pikpak/5号位/AV"]
source_max_attempts = 5
source_retry_seconds = 60
```

请把域名替换成自己的 AList HTTPS 域名。白名单按完整路径段限制，拒绝目录、跨域、越界、路径穿越、有歧义的转义、同名映射错误和多个不同镜像链接。
在 `/etc/aria2-115-workflow/environment` (root:root 0600) 增加 `ALIST_TOKEN="你的 AList token"`，使用 AList 实例允许 删除/读取 相应目录的最小权限 token（不同版本权限实现可能不同；若只能使用管理员 token，应谨慎启用）。不要替换原有 ARIA2_RPC_SECRET 或 115 配置；不要把 token 写进链接或命令行。AList 存储必须允许实际删除；回收站或永久删除行为由存储后端决定。

```bash
chmod 600 /etc/aria2-115-workflow/environment
115-workflow check
# 等待当前上传空闲，才重启工作流
systemctl restart aria2-115-workflow.service
115-workflow status
```

先在专用暂存目录使用自己创建的小测试文件验证，勿用重要文件。限制其他客户端同时写入/替换该目录中的同名文件；AList /api/fs/remove 仅基于路径删除，未提供按文件 ID/hash 条件删除的原子语义，因此即使二次校验也存在并发替换窗口。不要对白名单配置整个重要媒体库或只读归档目录。

- Hook 记录 Aria2 GID 与本地单文件身份；新增任务在入队时通过本地认证 RPC `tellStatus` 获取 `files[].uris`，必要时 worker 在开始上传前再尝试一次。只有完整且唯一的受信 AList /d/ 来源才绑定。URL 查询参数（包括 sign、token）不会进入 sources 表；路径只解码一次。取不到来源、已被 Aria2 清理、混合镜像或不在白名单时标记 unresolved，不阻挡原有上传和本地清理，也绝不猜测路径。
- 已完成的旧任务与升级前已入队的任务不自动补绑，不会自动清理历史源文件。
- 115 上传、本地文件校验及删除流程保持原样。**源文件清理只要求 jobs.state=completed、SQLite 中记录的原本地文件大小（字节）与 AList 返回的准确源文件大小相等**，同时校验已绑定的源路径和白名单、文件名一致且不是目录。本地已经删除时无需重新创建文件；历史任务无需保存 SHA1。
- 不重新查询 115、不计算或比较源文件 SHA1、不下载源文件内容；仅调用 AList 元数据及删除 API，避免额外网络流量。V1.1.0 中的 source_verify、source_download_prefix、source_redirect_hosts、source_stream_timeout 参数即使保留也已不生效，可删除。
- **取舍：** 相同文件名/大小不证明内容一致，也不能证明历史 115 副本现在仍存在。仅用于信任任务数据库和专用暂存目录的场景；禁止其他客户端更换同名源文件，尤其不要删除或移动已上传的 115 副本后再清理源文件。不信任这些前提时不要开启源文件清理。
- 删除前 SQLite 持久化源元数据和 removing 意图。重试时核对记录的源元数据，旧版本意图中的 SHA1 字段不再参与比较；若元数据发生变化则保留源文件。源路径在完整刷新列表中确认消失，则恢复为 done；从未发出删除请求且源已不存在则标记 missing。AList 缓存、网络和后端一致性仍可能使确认延迟。
- 源失败单独退避重试，达到次数后标为 failed；已完成的上传不会再次执行。暂停工作流会阻止下一次处理，不能撤销已发出的请求。不会因源清理失败恢复已经删除的本地文件。dry_run=true 或关闭源清理时，不发送 AList 请求。

### 历史任务显式绑定（示例）

仅对已完成且 SQLite 保存有效正整数文件大小的历史任务有效。传入真实来源链接（不要带授权 query 参数）。先预览，仅校验并显示绑定信息，不请求网盘、不入队：

```bash
115-workflow source-bind 216 'https://alist.example.com/d/pikpak/5%E5%8F%B7%E4%BD%8D/AV/example.mp4'
```

人工确认任务与来源正确、目录白名单、115 副本仍在，才使用 `--confirm`。这会排入独立源清理队列，若 worker 正在运行且 dry_run=false，之后可能立即删除源文件。已绑定项不能重绑为不同路径。
```bash
115-workflow source-bind 216 'https://alist.example.com/d/pikpak/5%E5%8F%B7%E4%BD%8D/AV/example.mp4' --confirm
115-workflow source-list
115-workflow source-retry 216
```
source-retry 只适用于 retry/failed，保留原来源与持久化删除意图，不重复上传。source-list 列出源清理情况；list 同时附带记录的本地 size（字节）与 source_state。状态：
- unbound：旧任务或功能未开启时入队，无源绑定。
- capture/unresolved：等待识别或无法确认可靠来源。
- pending/retry/removing：源清理待处理、退避重试、删除意图已持久化。
- done：已发出删除请求且之后确认源路径不存在；missing：首次处理时源路径已不存在，不能归因于本程序。
- failed：重试用尽，需要检查（包括权限、大小不一致、同名替换等）。

卸载保留队列；旧版本不会处理 sources 表。安装不会启用本功能或写入 AList token。测试只使用临时目录、模拟 115driver/RPC/AList API 和无效域名，未访问任何真实网盘。
