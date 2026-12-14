# aria2-115-workflow 使用手册

Aria2 下载完成后，工作流把文件加入本地队列，逐个上传到 115 网盘，再比对文件大小和 SHA1。你可以一直保留本地副本，也可以在校验通过后自动释放磁盘空间。

**首次安装只模拟，不上传、不删除。** 如果你已安装旧版，直接看[升级](#升级)：升级会沿用原来的上传和删除设置。

| 你想做什么 | 从这里开始 |
| --- | --- |
| 第一次安装 | [安装前准备](#安装前准备) → [安装](#安装) → [跑通第一个文件](#跑通第一个文件) |
| 看进度、暂停、重试、取消排队 | [管理队列](#管理队列) |
| 改目标目录、设置代理、保护磁盘、发送通知 | [配置与生效方式](#配置与生效方式) |
| 上传后清理 AList 或 PikPak 暂存文件 | [清理源文件](#清理源文件) |
| 任务不动、登录过期、文件没删 | [故障排查](#故障排查) |
| 更新或停用 | [升级](#升级) · [备份与卸载](#备份与卸载) |

适用范围：HTTP/HTTPS **单文件**下载，不支持 BT、多文件任务或目录上传。工作流靠 Aria2 的完成事件入队，不会扫描下载目录。请只传输有权保存的文件。当前版本 **v1.2.0**，历次改动见[更新记录](CHANGELOG.md)。

## 安装前准备

以下命令均在下载机上以 **root** 执行。示例环境为斐讯 N1（ARM64、Armbian / Debian 12）。需要 systemd、Bash 和 `/usr/bin/python3` 3.11 以上（含 3.11），无需 pip、Docker 或 Go。

### 1. 检查 Aria2

```bash
/usr/bin/python3 --version
systemctl list-units --type=service --all '*aria2*'
ps -C aria2c -o user,pid,comm
```

自动安装要求 Aria2 由 systemd 管理、以 root 运行，且直接启动 `aria2c`。**如果你的实例以普通用户运行，不要直接套用这套安装命令**，也不要仅为安装而提升服务权限。需要先单独规划 Hook、工作流、队列和凭据的访问权限。

检查 Aria2 实际加载的配置文件。下面只列出相关项，请修改已有项，不要重复添加，也不要照抄示例密钥。

```ini
dir=/data/downloads
enable-rpc=true
rpc-listen-all=false
rpc-listen-port=6800
rpc-secret=请替换为你自己的随机密钥
```

- `dir` 必须是已存在的绝对路径，不能是 `/` 或经过符号链接。建议用专用目录；服务启用了 `PrivateTmp`，不要把下载目录放在 `/tmp` 或 `/var/tmp`。
- 不要让其他程序改写、移动或替换排队中的文件。避免 Aria2 覆盖同名文件，也不要允许不可信用户写入此目录。
- RPC 仅应在本机监听。若刚改过配置，请等下载空闲后重启实际的 Aria2 服务，让配置与运行状态一致。已有 `on-download-complete` 时，先看[保留已有 Hook](#保留已有-hook)。

### 2. 准备 115 网盘

自行安装与 CPU 架构匹配的 [115driver](https://github.com/SheltonZhu/115driver)，在 115 中创建专用目标目录，例如 `/影片`。安装器**只检查驱动是否可执行**，不会下载、编译、升级或覆盖它。

```bash
command -v 115driver
115driver login      # 已登录可跳过
115driver whoami
115driver --json ls '/影片' --limit 100 --offset 0
```

确认账号正确、最后一条命令能列出目标目录。使用自定义驱动路径或账号配置时，手工检查和工作流要用同一套设置。不要把 Cookie 写进命令行或提交到仓库。

<details>
<summary>如何判断驱动版本是否兼容？</summary>

本项目按 [115driver 参考版本](https://github.com/SheltonZhu/115driver/tree/35be308463842bf50165f625cae680f47c01a89c) 的 CLI 调用驱动：

- `115driver --json ls 远端目录 --limit 100 --offset 0`：返回 `path`、`files`、`offset`、`has_more`，有下一页时提供 `next_offset`。
- `115driver --json upload 本地文件 远端目录`：上传单文件。
- `115driver --json stat 远端文件`：返回 `name`、`is_dir`、整数 `size`、`sha1` 和与目录列表一致的 `file_id`。

成功时程序应退出 0，标准输出为 `{"success":true,"code":0,"data":{...}}`。退出码 2 表示认证失败。驱动返回上传成功不等于校验通过；无法取得 SHA1 时，工作流不会只凭大小删除本地文件。

</details>

## 安装

本地包与在线安装**二选一**。以下是首次安装步骤，示例使用默认目标 `/影片`。如需改为 `/备份`，在预检和正式安装命令末尾都加 `--remote-dir '/备份'`。

### 方式一：使用本地压缩包

在压缩包所在目录执行。使用空目录解压，不要直接覆盖正在运行的 `/opt/aria2-115-workflow`。

```bash
workdir=$(mktemp -d)
tar -xzf aria2-115-workflow-v1.2.0.tar.gz -C "$workdir"
cd "$workdir/aria2-115-workflow"
bash install.sh --dry-run
```

如果下载的是 Release 附件，把文件名换成 `aria2-115-workflow.tar.gz`。已在解压后的项目目录中时，从 `bash install.sh --dry-run` 开始即可。

预检时核对 `Detected Aria2 service`、`Detected Aria2 config`、`Download directory` 和 `Remote directory`。新装应显示 `fresh (dry-run defaults)`。**如果显示 `upgrade`，说明系统已保留旧配置**，先检查原来的删除开关和队列。

确认无误后执行：

```bash
bash install.sh
```

### 方式二：从 GitHub Release 在线安装

需要 `curl`、`sha256sum` 和 `mktemp`，不需要 Git。先在 [Releases](https://github.com/holll/aria2-115-workflow/releases) 确认所需版本已有安装包和 `.sha256` 文件。**尚未发布的版本请使用本地包**。

```bash
install_dir=$(mktemp -d)
curl -fsSL https://raw.githubusercontent.com/holll/aria2-115-workflow/main/bootstrap.sh -o "$install_dir/bootstrap.sh"
# 阅读脚本、确认来源可信后，先预检
bash "$install_dir/bootstrap.sh" --version v1.2.0 --dry-run
```

确认预检结果后，在同一终端执行：

```bash
bash "$install_dir/bootstrap.sh" --version v1.2.0
```

省略 `--version v1.2.0` 会使用最新正式版。版本参数必须放在其他选项前。在线预检也会下载并校验安装包；同源 SHA256 可检查下载损坏，不能代替独立签名。

### 确认安装结果

安装器会把 Aria2 的 RPC 密钥同步到工作流环境文件，并添加 `on-download-complete=/opt/aria2-115-workflow/hook.sh`。如果 Aria2 已在运行，正式安装会通过本机 RPC 验证认证；安装预检不会连接 RPC 或网盘。

新增 Hook 后，只有 Aria2 正在运行、RPC 检查成功且没有活动或等待任务时，安装器才会尝试自动重启 Aria2。若提示 `Hook saved` 需手动重启，等下载空闲后执行 `systemctl restart aria2.service`（换成预检显示的服务名）。**未加载 Hook 之前完成的下载不会自动补入。**

```bash
115-workflow check
115-workflow status
systemctl is-active aria2-115-workflow.service aria2-115-disk.timer
```

新装应看到 `dry_run = True`、`driver executable = True`，两项服务状态均为 `active`。此时磁盘定时器虽然在运行，但保护开关默认关闭。`check` 不检查 115 登录状态，`status` 也不能代替 `systemctl` 判断进程是否存活。

## 跑通第一个文件

用一个自己创建、可以丢弃的小文件测试，例如 `demo.txt`。**先验证入队，再验证上传，最后决定是否删除。** 如果只想备份，做到第 2 步即可。

### 1. 模拟运行，确认下载能入队

通过 Aria2 下载测试文件，不要直接复制到下载目录。下载完成后执行：

```bash
115-workflow list --table
115-workflow list
115-workflow logs
```

预期：表格里出现 `pending`，JSON 中 `path` 是完整本地路径，`target` 是预期的 115 目录。日志每轮可能重复显示 `dry-run job …: would upload, verify, conditionally delete`。按 `Ctrl+C` 退出日志查看，不会停止服务。

> `install.sh --dry-run` 是安装预检，不写队列。配置里的 `dry_run = true` 是运行模拟，**会把下载写入真实队列**，但不会上传、删除、发通知或执行磁盘暂停。关闭模拟后，积压任务也会开始处理。请先逐条核对，不需要的任务按[移除队列记录](#移除队列记录)处理。

### 2. 开启上传，保留本地文件

编辑 `/etc/aria2-115-workflow/config.toml`。只修改以下键，保留其他设置；旧配置缺少的键可新增，每个键只能出现一次。

```toml
dry_run = false
delete_after_verify = false
source_delete_after_verify = false
```

检查通过后重启工作流，查看结果：

```bash
115-workflow check && systemctl restart aria2-115-workflow.service
watch -n 5 '115-workflow list --table'
```

看到 `verified` 后，确认 115 中有 `demo.txt`，本地文件也仍在。按 `Ctrl+C` 退出监看。工作流会先查 115：同名且校验一致就复用已有文件；同名但内容不符、出现多个同名项或缺少 SHA1 时，不主动覆盖，也不删除本地文件。

### 3. 可选：校验通过后删除本地文件

确认你需要的是搬运而非备份，再将 `delete_after_verify` 改成 `true`，保持 `dry_run = false`、`source_delete_after_verify = false`。等当前任务空闲后按上一步检查并重启工作流。

用**另一个文件名**再下载一次。预期状态为 `completed`，115 副本存在，本地文件已删除。原来处于 `verified` 的任务不会因改开关被追溯删除。`completed` 只表示本地处理完成，不表示 AList 源文件已删除。

| 运行方式 | `dry_run` | `delete_after_verify` | `source_delete_after_verify` | 正常结果 |
| --- | --- | --- | --- | --- |
| 模拟（新装默认） | `true` | `false` | `false` | `pending`，只入队 |
| 备份到 115 | `false` | `false` | `false` | `verified`，保留本地 |
| 搬运到 115 | `false` | `true` | `false` | `completed`，清理本地 |
| 搬运并清理受信任的源文件 | `false` | `true` | `true` | `completed` 后单独处理 `SOURCE`，还须[配置 AList](#清理源文件) |

## 管理队列

### 查看进度和错误

```bash
115-workflow status                    # 总览：模拟、暂停、磁盘和各状态数量
115-workflow list --table              # 一行一个任务
watch -n 5 '115-workflow list --table' # 每 5 秒刷新，Ctrl+C 退出
115-workflow list                      # 每行一条 JSON，含 GID、路径、目标、错误
115-workflow source-list               # 只看源清理记录
115-workflow logs                      # 跟踪上传和磁盘保护日志
```

表格示例：

```text
  ID  UPLOAD     SOURCE      TRY     GiB  FILE
   1  verified   -             1    0.00  demo.txt
   2  completed  retry         1    1.25  sample.mp4
```

`ID` 是工作流编号，不是 Aria2 的 `gid`。`TRY` 是上传流程的尝试次数，不是进度百分比，也不是源清理次数。`GiB` 保留两位小数，小文件可能显示 `0.00`，精确字节数见 JSON 的 `size`。第二行表示上传和本地清理已完成，**只需检查源清理**。

| `UPLOAD` | 含义 | 你需要做什么 |
| --- | --- | --- |
| `pending` | 已入队，尚未处理 | 模拟时正常；否则看 `paused` 和服务状态 |
| `uploading` | 正在计算 SHA1、检查远端、上传或校验 | 等待；大文件可能长时间停在此阶段 |
| `retry` | 本次失败，等待重试 | 看 JSON 的 `error`，通常会自动重试 |
| `failed` | 尝试次数已耗尽 | 排除原因后执行 `retry ID` |
| `cleaning` | 已校验，正在清理本地文件或等待恢复 | 检查本地权限与 `error`；耗尽次数后仍显示此状态 |
| `verified` | 已校验，保留本地文件 | 已结束，无需重试 |
| `completed` | 已校验，本地文件已清理 | 若开启源清理，另看 `SOURCE` |

### 暂停、恢复和重试

下文中的 `42`、`1234567890abcdef` 和路径都是示例，操作前请用 `115-workflow list` 核对实际值。

| 目的 | 命令 | 作用范围 |
| --- | --- | --- |
| 暂停领取任务 | `115-workflow pause` | 不打断正在进行的处理，不阻止新下载入队，不暂停 Aria2 |
| 恢复领取 | `115-workflow resume` | `status` 中 `paused` 从 `"1"` 变为 `"0"`；重启服务不会自动清除暂停 |
| 重试一条 | `115-workflow retry 42` | 重置 `failed`、`retry` 或已耗尽次数的 `cleaning` |
| 批量重试 | `115-workflow retry` | 重置所有符合上述条件的任务，先检查错误原因 |
| 只重试源清理 | `115-workflow source-retry 42` | 仅限源状态 `retry` 或 `failed`，不重新上传 |

工作流串行运行。每轮先处理已到期的历史源清理，再依次处理上传；每项完成后先尝试该项的源清理，再处理下一项。AList 响应慢时，后面的上传也会等待。

### 移除队列记录

适合取消尚未上传的任务，或逐条清理历史。**只删除队列及关联源记录，不删本地、115 或 AList 文件，不取消 Aria2 下载。** 记录移除后，同一完成事件可能再次入队。即使在模拟模式下，此操作也会写数据库。

1. 执行 `115-workflow pause`，等当前上传和清理结束。用 `115-workflow list` 同时核对 `id`、`gid`、路径和状态。
2. 停止工作流再移除。仅暂停不够，运行中的进程仍持有队列锁。

   ```bash
   systemctl stop aria2-115-workflow.service
   115-workflow remove 42 --gid 1234567890abcdef --confirm
   115-workflow list --table
   ```

3. 无论移除成功与否，都要按原计划恢复服务。若原本就需要暂停，跳过 `resume`。

   ```bash
   systemctl start aria2-115-workflow.service
   115-workflow resume
   ```

允许移除 `pending`、`retry`、`failed`、`verified` 和符合条件的 `completed`。`uploading`、`cleaning`、源状态 `removing` 都会被拒绝。`completed` 若有关联源记录，只有源状态为 `done` 才能移除，`missing` 也不例外。不要手工改库绕过检查。

### 补录漏掉的下载

Hook 未生效、断电或数据库不可写时，完成事件可能丢失。先在 Aria2 / AriaNg 确认任务确实下载完成，再使用实际的 16 位十六进制 GID、文件数 `1` 和绝对路径：

```bash
115-workflow enqueue 1234567890abcdef 1 '/data/downloads/demo.txt'
115-workflow list --table
```

文件必须位于下载根目录内，非空、非链接，并且没有对应的 `.aria2` 控制文件。不要为通过检查而删除控制文件。同一 GID、路径和文件指纹会去重；不要给不确定是否完成的文件补录。

## 配置与生效方式

| 位置 | 用途 |
| --- | --- |
| `/etc/aria2-115-workflow/config.toml` | 正式配置，安装后改这里，不要改仓库里的[模板](config.toml) |
| `/etc/aria2-115-workflow/environment` | RPC 密钥、驱动账号、代理和令牌，参考[环境变量示例](environment.example)；保持 `root:root`、权限 `0600` |
| `/var/lib/aria2-115-workflow/queue.sqlite3` | 默认队列，含任务、暂停状态、源记录等 |
| `/var/lib/aria2-115-workflow/install-backups/` | 安装时被替换文件的备份，可能含旧密钥，不是队列备份 |
| `/opt/aria2-115-workflow/` | 运行程序和 Hook，由安装器维护 |

改动配置后先执行 `115-workflow check`，核对 `driver executable = True`，等上传和清理空闲后执行 `systemctl restart aria2-115-workflow.service`。命令行读取磁盘上的配置，**常驻进程需重启才会加载新设置**。Hook 和磁盘检查则在下次调用时读取配置。

### 目标目录和重试参数

| 配置键 | 默认值或来源 | 使用说明 |
| --- | --- | --- |
| `download_root` | Aria2 的 `dir` | 要与实际下载目录一致；有未完成任务时不要迁移 |
| `remote_dir` | `"/影片"` | 在 115 中先建目录。入队时保存目标，修改只影响之后入队的文件 |
| `driver` | 新装优先查找 `PATH`，否则 `/usr/local/bin/115driver` | 必须是可执行文件的绝对路径，升级沿用原路径 |
| `database` | 上表中的队列路径 | 指向新路径会切换队列，不会迁移旧任务 |
| `poll_seconds` | `10` | 每轮处理结束后的等待秒数 |
| `max_attempts` / `retry_seconds` | `5` / `60` | 最多尝试 5 次；默认失败后等 60、120、240、480 秒，单次退避最多 3600 秒 |
| `upload_timeout` / `query_timeout` | `21600` / `120` | 单次上传超时 6 小时；驱动查询和 AList 请求超时 120 秒 |
| `rpc_url` | `http://127.0.0.1:6800/jsonrpc` | 按 Aria2 端口生成，仅使用本机回环 HTTP |

### 只给 115driver 设置代理

在环境文件里添加下列一行，替换地址；若需要用户名和密码，对其中的特殊字符做 URL 编码。

```ini
WORKFLOW_DRIVER_PROXY=socks5://127.0.0.1:1080
```

重启工作流后，它只给驱动子进程设置大小写两套 HTTP / HTTPS 代理变量，并排除本机地址。Aria2 RPC 和 AList 请求不走该代理。驱动和 OSS SDK 是否使用代理由它们自身决定。删除该行后恢复继承原有环境；如果不需要旧的通用代理变量，也要单独移除。

自定义账号可在同一文件设置 `DRIVER115_CONFIG`、`DRIVER115_PROFILE`。直接在终端运行 `115driver` 不会自动加载这份 systemd 环境文件。

### 磁盘空间保护

只建议用于**所有下载都在同一文件系统的专用 Aria2 实例**。确认本机 RPC 可用，环境文件中的 `ARIA2_RPC_SECRET` 正确，再修改正式配置：

```toml
disk_guard = true
min_free_gib = 10
resume_free_gib = 15
```

在非模拟模式下，定时器约每 15 秒检查一次。剩余空间低于 10 GiB 时，强制暂停该实例活动和等待中的下载；恢复到至少 15 GiB 时，只恢复工作流记下的任务。阈值须满足 `0 < min_free_gib < resume_free_gib`，并为两次检查之间的写入预留空间。

```bash
systemctl list-timers aria2-115-disk.timer
115-workflow disk-paused
journalctl -u aria2-115-disk.service -n 50 --no-pager
```

`pause` 不会关闭磁盘保护。不要再次手动暂停已被保护机制暂停的同一任务，否则恢复时无法区分原因。关闭保护或卸载前先核对 `disk-paused` 并恢复下载；若暂停后突然断电，个别任务可能未被记录，需在 AriaNg 中手动检查。

### 通知脚本

默认 `notify_command = []`。如果已有可执行的通知脚本（例如 MeoW），在正式配置中填入实际路径：

```toml
notify_command = ["/usr/local/bin/meow-notify"]
```

工作流把消息作为最后一个参数传给脚本。把脚本需要的昵称等变量放在环境文件中。成功、最终失败、认证异常等事件可触发通知；脚本失败不会改变任务结果。只使用可信脚本，因为它以 root 身份运行。

## 清理源文件

**默认关闭。这里删的是 AList 下载链接指向的原文件，例如挂载在 AList 下的 PikPak 文件，不是 115 副本。** 不需要清理原文件时，保持 `source_delete_after_verify = false` 即可。

启用前必须接受两个限制：

- 只有 `completed` 任务才能清理源文件，此时本地副本已经删除。源清理失败不会恢复本地文件，也不会重复上传。
- 清理时检查受信域名、白名单路径、文件名、文件类型以及与队列记录一致的字节数，**不比对源文件 SHA1，也不重新查询 115**。同名同大小不代表内容相同。AList 按路径删除，无法防止检查后文件被替换。仅授权独占的暂存目录，不要授权整个媒体库。是否进入回收站取决于存储后端。

### 启用并验证

1. 先在 115 确认上传校验正常，再准备一个专用的 AList 暂存目录。以链接 `https://alist.example.com/d/pikpak/inbox/sample.mp4` 为例，白名单填 `/pikpak/inbox`，不含 `/d`、文件名或结尾斜杠。
2. 在正式配置中修改以下键。`source_alist_url` 仅填 HTTPS 站点地址，不加路径或末尾斜杠。

   ```toml
   dry_run = false
   delete_after_verify = true
   source_delete_after_verify = true
   source_alist_url = "https://alist.example.com"
   source_allowed_roots = ["/pikpak/inbox"]
   source_max_attempts = 5
   source_retry_seconds = 60
   ```

3. 在环境文件中新增 `ALIST_TOKEN="替换为实际令牌"`，保留原有变量。只授予所需目录的读取和删除权限。确认文件权限为 `0600`，执行 `115-workflow check`，空闲后重启工作流。
4. 通过 Aria2 从该目录下载一个可丢弃的小文件，保留原文件名。用 `115-workflow list --table` 观察 `UPLOAD` 和 `SOURCE`，再用 `115-workflow source-list` 查看详情。成功时两列分别为 `completed` 和 `done`，请同时核对 115 副本和源目录。

开启功能后，新任务会尝试通过 Aria2 RPC 获取完成任务的 URI。所有 URI 必须指向同一个受信 `/d/` 文件，签名等查询参数不会保存在源记录中。若 Aria2 已丢弃完成记录、下载时重命名或使用了不同来源的镜像，可能无法绑定。**来源识别失败不会阻止上传或本地删除。**

| `SOURCE` | 含义与处理 |
| --- | --- |
| `-` / `unbound` | 没有源记录；开启功能不会自动补绑旧任务 |
| `capture` / `unresolved` | 等待识别或无法确认来源；核对原始链接和 `source_error` |
| `pending` | 已绑定，等待主任务 `completed` 和后续清理 |
| `removing` | 已记录删除意图，正在删除或等待恢复确认；不要替换同名文件 |
| `retry` / `failed` | 等待重试或已耗尽次数；排查权限、大小和元数据后用 `source-retry ID` |
| `done` | 已记录删除意图，刷新目录后确认路径不存在 |
| `missing` | 首次清理就没找到源文件，不能确认是工作流删除的 |

### 为历史任务手动绑定来源

仅适用于已启用源清理、状态为 `completed`、记录大小为正且尚未成功绑定的任务。先确认 115 副本仍在，再用**不带签名或令牌**的链接预览：

```bash
115-workflow source-bind 42 'https://alist.example.com/d/pikpak/inbox/sample.mp4'
```

预览只校验绑定信息，不请求网盘，输出应含 `"scheduled": false`。核对 ID、文件名、来源和目录后，才执行下列命令。**确认后会写入清理队列，运行中的非模拟服务可能立即删除源文件。**

```bash
115-workflow source-bind 42 'https://alist.example.com/d/pikpak/inbox/sample.mp4' --confirm
115-workflow source-list
```

已绑定的任务不能改绑到另一条路径。源清理失败时优先查明原因，不要反复绑定。关闭功能后会停止后续处理，但不会撤回已发出的请求，也不会清空已有记录；重新启用前检查积压项。

## 升级

安装器会保留正式配置、SQLite 队列、驱动和登录凭据，默认重新同步 `ARIA2_RPC_SECRET`。从旧版升级到 v1.2.0 不需要手动迁移数据库。**原本已开启的上传和删除仍然有效**，重启后会继续处理积压任务。

1. 先执行 `115-workflow status` 和 `115-workflow list`，核对任务与删除策略。重要队列建议先[备份](#备份与卸载)。
2. 将新包解压到独立目录，进入含 `install.sh` 的目录，执行预检：

   ```bash
   bash install.sh --dry-run --no-restart-aria2
   ```

3. 确认显示 `upgrade`，目录及驱动路径正确。等待上传和清理空闲后执行：

   ```bash
   bash install.sh --no-restart-aria2 --restart-workflow
   115-workflow check
   115-workflow status
   115-workflow list --table
   systemctl is-active aria2-115-workflow.service aria2-115-disk.timer
   ```

在线升级时，用[在线安装](#方式二从-github-release-在线安装)中的 `bash "$install_dir/bootstrap.sh" --version v1.2.0` 替换上述 `bash install.sh`，保留后面的选项。若有新 Hook 待加载，仍需在下载空闲时手动重启 Aria2。

不加 `--restart-workflow` 时，升级默认不重启已有服务。可稍后手动执行 `systemctl restart aria2-115-workflow.service aria2-115-disk.timer`。若升级前手动执行过 `pause`，核对队列后再 `resume`。

### 安装参数速查

| 选项 | 何时使用 |
| --- | --- |
| `--dry-run` | 预览安装计划，不写系统配置、不更改服务或队列 |
| `--remote-dir '/影片'` | 仅首次安装指定 115 目录；已有配置时改 `remote_dir` |
| `--aria2-service my-aria2.service` | 服务名称特殊或检测到多个实例 |
| `--aria2-conf /etc/aria2/aria2.conf` | 核对实际生效的配置路径，不能强制改用另一份配置 |
| `--no-restart-aria2` | 有持续下载时禁止自动重启 Aria2 |
| `--restart-workflow` | 空闲时重启工作流和磁盘定时器，加载新版本 |
| `--no-configure-aria2` | 不写入完成 Hook，改为手工接入 |
| `--keep-rpc-secret` | 不自动同步 RPC 密钥，需自行保证环境文件正确 |

默认启用 `--configure-aria2` 和 `--sync-rpc-secret`。同时传入 `--no-configure-aria2 --keep-rpc-secret` 会跳过自动服务发现，需自行核对目录、RPC、凭据和 Hook。

### 保留已有 Hook

若已有不同的 `on-download-complete`，安装器会停止，不会覆盖。预检和正式安装都加 `--no-configure-aria2`，再把下面的调用接入原脚本，确保三个原始位置参数仍未改变，并按原脚本的错误处理策略安排调用顺序：

```bash
/opt/aria2-115-workflow/hook.sh "$@"
```

原脚本不能在工作流处理前移动、改名或删除文件。不要重复配置两个 `on-download-complete`。修改 Aria2 配置后，等下载空闲再重启对应服务，重新用小文件验证入队。

## 故障排查

先运行 `115-workflow status`、`115-workflow list` 和 `115-workflow logs`。上传看 `error`，源清理看 `source_error`。分享输出前遮盖文件路径、域名、账号、令牌和签名链接。

| 现象 | 检查与处理 |
| --- | --- |
| `Cannot uniquely identify Aria2 service` | 用 `systemctl list-units --type=service --all '*aria2*'` 找到实际服务，安装时加 `--aria2-service`。检查是否直接启动 `aria2c`，避免命令行覆盖目录、RPC 或 Hook |
| `115driver is missing or not executable` | 检查 `command -v 115driver` 和执行权限。升级按正式配置的 `driver` 查找，不会自动改用其他路径 |
| RPC 认证失败或端口不一致 | 检查实际配置的 `enable-rpc`、`rpc-secret`、端口及工作流的 `rpc_url`。确认 Aria2 已加载修改，再重跑安装器同步密钥 |
| 下载完成却没有记录 | 确认 Hook 已加载、单文件路径在 `download_root` 内、没有 `.aria2` 控制文件。检查 Aria2 服务日志，需要时[手工补录](#补录漏掉的下载) |
| 一直 `pending` | 检查 `dry_run`、`paused` 和 `systemctl status aria2-115-workflow.service`。模拟模式不会消耗尝试次数；实际运行时也要等待前面的任务 |
| `115driver authentication failed` | 认证失败会全局暂停。用服务对应的账号执行 `115driver login`、`115driver whoami`；核对任务后按需 `115-workflow retry 42`，再 `115-workflow resume` |
| `duplicate remote names` 或 `remote conflict or incomplete SHA1/size verification` | 在 115 中检查重名、文件大小、SHA1 和驱动兼容性。保留本地文件，明确冲突原因后再重试 |
| `local file identity changed` | 入队后文件被修改或替换。不要盲目重试；确认实际下载内容和路径，重新核实完成事件 |
| `verified` 但本地没删 | 这是保留本地模式的正常终态。打开删除开关不会补删，也不能用 `retry` 强制清理 |
| `completed` 但源文件没删 | 看 `SOURCE` 和 `source_error`，核对白名单、文件名、大小、读取与删除权限。历史任务可能要手动绑定 |
| `worker running` 或 `unfinished source cleanup` | 移除记录前停止空闲的工作流；若源清理未完成，先检查源状态，不能用 `--confirm` 跳过保护 |

异常重启后，非模拟工作流会恢复中断的 `uploading` 任务，先核对远端再决定是否上传。若清理期间断电且本地文件已不存在，会用已保存的 SHA1 重新验证 115 副本。不要直接修改 SQLite 状态。

如需手工跑一轮，先停止空闲的工作流，再执行 `115-workflow run --once`，完成后启动服务。每轮最多取 100 条到期的主任务。**这不是模拟命令**，会遵循当前配置和暂停状态；终端也不会自动继承 systemd 中的驱动账号或代理设置。

## 备份与卸载

### 备份

妥善保存正式配置、环境文件和驱动凭据。SQLite 队列使用 WAL，运行中不要只复制主数据库文件。下面用 Python 的 SQLite 在线备份接口创建独立快照；若改过 `database`，请先替换路径。

```bash
umask 077
backup_dir=$(mktemp -d /root/aria2-115-backup.XXXXXXXX)
cp -a /etc/aria2-115-workflow "$backup_dir/"
/usr/bin/python3 - "$backup_dir/queue.sqlite3" <<'PY'
import sqlite3, sys
src = sqlite3.connect('file:/var/lib/aria2-115-workflow/queue.sqlite3?mode=ro', uri=True)
dst = sqlite3.connect(sys.argv[1])
src.backup(dst)
dst.close()
src.close()
PY
printf '备份目录：%s\n' "$backup_dir"
```

此示例不包含驱动登录凭据或下载文件。备份含敏感信息，请勿公开。恢复前停止写入队列的服务、定时器和 Hook，核对磁盘文件与远端副本后再恢复处理，避免旧队列触发非预期的清理。

### 卸载

1. 执行 `115-workflow pause`，等当前任务结束。运行 `115-workflow disk-paused`，在空间充足时恢复被暂停的下载。
2. 从 Aria2 配置中去掉本工作流的 `on-download-complete`，或从原脚本中去掉链式调用。下载空闲后重启 Aria2，确认不再调用工作流。
3. 在解压后的项目目录执行 `bash uninstall.sh --confirmed`。

卸载会移除工作流程序、命令和 systemd 单元，**保留配置、队列、驱动、凭据和下载文件**。重新安装会识别旧配置，不会自动恢复到首次模拟模式。重新启用前检查删除开关和暂停状态。

---

**参考资料**：[Aria2 完成事件](https://aria2.github.io/manual/en/html/aria2c.html#event-hook) · [Aria2 RPC](https://aria2.github.io/manual/en/html/aria2c.html#rpc-interface) · [AList 文件 API](https://alistgo.com/guide/api/fs.html) · [模拟测试记录](TEST-RESULTS.txt)

如需在源码目录自测，运行 `python3 -m unittest discover -s tests -v`。测试使用临时文件和模拟服务，不代表已在你的设备、账号和存储后端上验证真实上传或删除。
