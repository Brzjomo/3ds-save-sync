# 3DS Save Sync

基于 WebDAV 的 Citra 模拟器 3DS 存档同步工具。在 PC 和 WebDAV 云盘（123Pan、NextCloud 等）之间双向同步游戏存档，方便在手机或其他设备上继续游玩。

## 安装

### 环境要求

- Python 3.10+
- pip

### 从源码安装

```bash
git clone https://github.com/Brzjomo/3ds-save-sync.git
cd 3ds-save-sync
pip install .
```

安装后 `3dssavesync` 命令全局可用。

### 验证安装

```bash
3dssavesync --version
```

## 快速开始

```bash
# 创建配置文件（交互式）
3dssavesync init

# 查看同步状态
3dssavesync status

# 双向同步
3dssavesync sync
```

## 配置

### init 命令

```bash
3dssavesync init
```

按提示填写：

| 项目 | 说明 |
|---|---|
| WebDAV URL | 服务器地址，默认 `https://webdav.123pan.cn/webdav` |
| WebDAV 用户名 | 你的账号 |
| WebDAV 密码 | 你的密码 |
| WebDAV 认证目录 | WebDAV 根目录下的子目录，默认 `3ds-save-sync` |
| Nintendo 3DS 目录 | Citra 存档路径，自动填充当前用户名 |
| 同步方向 | `upload` / `download` / `bidirectional` |
| 冲突处理 | `newest`（较新的 mtime 胜出）/ `skip`（跳过冲突文件） |

> **密码安全**：设置环境变量 `WEBDAV_PASSWORD` 可避免密码明文保存在配置文件中。

### 配置文件位置

```
%APPDATA%/ds_save_sync/config.toml
```

### 查看/修改配置

```bash
3dssavesync config show
3dssavesync config set webdav.url "https://example.com/webdav"
3dssavesync config set paths.nintendo_3ds "C:/Users/you/AppData/Roaming/Citra/sdmc/Nintendo 3DS"
3dssavesync config set sync.direction bidirectional
```

## 命令说明

### `status` — 查看状态

显示本地和云端存档概览：

```bash
3dssavesync status
# 显示详细文件列表：
3dssavesync status --verbose
```

### `sync` — 双向同步

默认模式，按文件粒度比较，最新的文件胜出：

```bash
3dssavesync sync
3dssavesync sync --verbose
```

同步时会显示实时进度：

```
[ 2.3s] (1/4) 00040000_0011c500 ↑ data/00000001/main
[ 5.1s] (1/4) 00040000_0011c500 ✓
```

图标含义：`↑` 上传、`↓` 下载、`–` 跳过、`!` 冲突、`✘` 删除

### `upload` — 上传

强制将本地存档上传到云端：

```bash
# 全部上传
3dssavesync upload

# 单个游戏
3dssavesync upload 00040000_0011c500
```

### `download` — 下载

强制将云端存档下载到本地：

```bash
# 全部下载
3dssavesync download

# 单个游戏
3dssavesync download 00040000_0011c500
```

### `backup` — 备份管理

管理本地和云端的 ZIP 备份：

```bash
# 列出备份
3dssavesync backup list
3dssavesync backup list 00040000_0011c500

# 从本地备份恢复
3dssavesync backup restore <备份文件名> <存档ID>
```

### `config` — 配置管理

```bash
3dssavesync config show
3dssavesync config set <section.key> <value>
```

## 工作原理

### 本地目录结构

```
%APPDATA%/Citra/sdmc/Nintendo 3DS/
  └─ <id0>/
      └─ <id1>/
          ├─ title/
          │   ├─ 00040000/           ← title_high
          │   │   ├─ 0011c500/       ← title_low  (游戏存档)
          │   │   │   ├─ data/00000001/main
          │   │   │   └─ ...
          │   │   └─ 001b5000/
          │   └─ ...
          └─ _ds_save_sync_backups/  ← 本地 ZIP 备份
```

配置时只需填到 `Nintendo 3DS` 目录即可，程序会自动寻找 `<id0>/<id1>` 子目录。

### 云端目录结构

```
{auth_dir}/
  ├─ saves/
  │   ├─ 00040000_0011c500/         ← save_id = {title_high}_{title_low}
  │   │   ├─ data/00000001/main
  │   │   ├─ .ds_meta.json           ← mtime 元数据，用于时间戳保持
  │   │   └─ ...
  │   └─ 00040000_001b5000/
  ├─ backups/                        ← 云端 ZIP 备份
  └─ .metadata/
      └─ sync_state.json             ← 同步状态记录
```

### 同步逻辑

逐文件比较，mtime 容差 0.01 秒：

1. **仅本地有** → 上传
2. **仅云端有** → 下载
3. **两边都有，mtime 一致** → 跳过
4. **两边都有，一边更新** → 较新的胜出
5. **两边自上次同步后都变了** → 最新的胜出

### 时间戳保持

WebDAV 服务器在上传时会覆盖文件的 `Last-Modified` 为上传时间。工具在每个存档目录下保存 `.ds_meta.json`，记录每个文件的原始 mtime。所有比较以 meta 中的 mtime 为基线：

- PC 上传 → 服务器时间戳变了 → 不影响判断（meta 记录的是原始时间）
- 手机上传新文件 → 云盘有新文件 → 检测为远端变化 → 下载到 PC
- 手机更新已有文件 → 服务器时间戳与 meta 不一致 → 检测为远端变化 → 下载到 PC

如需在手机上用 FolderSync 等工具与同一个 WebDAV 目录同步，直接将手机端的 Citra 存档目录指向本工具使用的 `0004000` 目录即可。

## 注意事项

- **排除的扩展名**：`.7z` `.zip` `.rar` `.tar` `.gz` `.bz2` `.xz` `.zst`（压缩包文件，可配置）
- **备份机制**：覆盖前自动创建本地 ZIP 备份，每游戏默认保留最近 5 个
- **首次同步**：会传输文件以建立基线，之后未更改的文件会跳过
- **慢速网络**：请求超时默认 120 秒，可通过 `webdav.timeout` 配置
- **多端同步**：`.ds_meta.json` 存储在云端，所有客户端共享同一份时间戳记录
