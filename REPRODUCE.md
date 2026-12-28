# 歷史備份還原流程

**全新設備請使用 [distribution/README.md](distribution/README.md) 的固定版本安裝器。**
下方流程需要既有主機的私人備份，保留供歷史還原使用；不要拿它取代 `2026.11.15-rc1` 的新機建置與驗收流程。

**目標讀者：** Claude Code（或任何 AI agent）在一台**空的 Ubuntu 22.04 / 24.04** 上
把本 repo 記錄的某台主機狀態 1:1 復刻出來。

**期望產出：** 全部 podman 服務跑起來，cockpit 可連，`scripts/verify.sh` 全綠。

---

## Step 0 — 決定要復現哪一台

`ls -d */` 列出所有 host folder。挑一個作為 `HOST`（例如 `1-N100-second-host`）。

```bash
export HOST=1-N100-second-host
```

公開的 host folder 已把帳號、主機名稱、位址、網域與環境變數值換成占位字（`<user>`、`<host>`、
`192.0.2.x`、`example.com`、`<domain>`、`<redacted>`）。這是 `scripts/lib/neutralize.py` 的啟發式遮蔽，
不保證完整，例如抓不到 `redis-server --requirepass`、`redis-cli -a`、`mysql -p` 這類參數後的密碼、
第一段是機密字眼而形狀像主機名稱的鍵下 1 到 65535 的數字（`password.reset.app: 8080` 的 `8080` 保留），
以及與占位字同名、寫在角括號裡的使用者、主機或 `CAPTURE_REDACT` 名稱（名稱是 `domain` 時 `<domain>` 原樣
保留，與占位字無從分辨）；同樣形狀的鍵下，位址與連接埠以外的無害值反而會多遮（例如
`--add-host=auth.example.com:host-gateway` 與 `extra_hosts` 寫法裡的 `host-gateway` 換成 `<redacted>`），
多遮比少遮安全，這是刻意接受的（完整例子見 [README](README.md)）：capture 的結果要逐行檢查 `git diff`
才能 commit。`restore.sh` 不會用 repo 的
副本覆蓋已安裝的 systemd unit（backup tar 還原的或原本就有的）；repo 中仍含占位字的 unit 不安裝，腳本最後
列出它們並以狀態 4 結束，請從原主機的私人備份取回。狀態 4 是刻意的非零結束（拒絕把還原當成已完成），
不是要「修好再繼續」的腳本錯誤，作法見 Step 4。

---

## Step 1 — 底座：跑 `ubuntu-skills/podman-host-bootstrap`

本 repo **不重複造輪子**。裝 podman + cockpit + linger + subuid/gid 這些通用步驟
交給姊妹 repo：

```bash
[ -d ~/ubuntu-skills ] || git clone "${UBUNTU_SKILLS_REPO:?先設定 ubuntu-skills 的 clone 網址}" ~/ubuntu-skills
bash ~/ubuntu-skills/podman-host-bootstrap/verify.sh || \
  echo "→ 先跑 ubuntu-skills/podman-host-bootstrap/SKILL.md 的 Step 1–5 再回來"
```

（該 skill 的 SKILL.md 是 Claude Code 讀的指令集；如果你是純腳本，見裡面的 apt
install / linger / socket 命令。）

---

## Step 2 — 取得 backup tar

Backup **不在 git 裡**。從 `$HOST/snapshot-manifest.md` 讀 sha256 + 檔名 + 原始路徑，
然後把 tar 拿過來：

```bash
cat $HOST/snapshot-manifest.md
```

複製到目標機：

- 若使用者已把 tar 放到 `/tmp/backup-$HOST.tar.zst` → 直接進 Step 3。
- 否則 scp / rsync 從源機拉過來。若沒有 tar → **停下來問使用者**。

驗證 sha256：
```bash
want=$(awk -F'|' '/^\| sha256 \|/{gsub(/ /,"",$3); print $3; exit}' $HOST/snapshot-manifest.md)
have=$(sha256sum /tmp/backup-$HOST.tar.zst | awk '{print $1}')
[ "$want" = "$have" ] && echo "OK" || { echo "sha256 mismatch"; exit 1; }
```

---

## Step 3 — 收集 external secrets

看看哪些需要人工提供：
```bash
bash scripts/list-secrets.sh $HOST
```

典型清單：`ANTHROPIC_API_KEY` / `MINIMAX_API_KEY` / `HOMEASSISTANT_TOKEN` /
`CF_API_TOKEN` / `CF_ACCOUNT_ID` / `CF_ZONE` / Claude OAuth JSON / VK admin creds。

存到 `~/.homelab/secrets.env`（mode 600）— 一行一 `KEY=value`。復原腳本會 source。

---

## Step 4 — 執行 restore

```bash
bash scripts/restore.sh $HOST
```

腳本會：
1. Preflight（`podman`, `podman-compose`, `zstd` etc.）
2. 校驗 `/tmp/backup-$HOST.tar.zst` sha256
3. 先依 install-list.md 的 repo 列把各 repo `git clone` 回原路徑（已有檔案但沒有 `.git` 的資料夾不動，
   只提示；資料夾沒有 install-list.md 時提示後不 clone，繼續下一步），再解開 tar，把
   `~/.config/systemd/user/`、`~/.cloudflared/`、`~/ha-config/`、`~/matter-server-data/`、各服務 `.env` 復原
4. 匯入 podman volumes（來自 tar 內 `podman-volumes/*.tar`）
5. 按順序 `podman-compose up -d`（cf-tunnel → webgui → immich → n8n → ha-mcp → hermes → vibe-kanban）
6. `systemctl --user enable` unit：已安裝的不覆蓋，repo 中仍含占位字的不安裝（最後列出，狀態 4）

以狀態 4 結束是刻意的：還原尚未完成。停下來向使用者取得原主機私人備份裡的那些 unit（腳本已列出），放進
`~/.config/systemd/user/`，執行 `systemctl --user daemon-reload` 並 enable 後，再進 Step 5。

---

## Step 5 — Verify

```bash
bash scripts/verify.sh $HOST
```

全綠 = 復現成功。若有 fail：
- 看 `podman ps -a` 確認容器狀態
- 看 `journalctl --user -u podman-<name>.service` 找錯
- 若 Postgres 空 → 檢查 tar 內 `pgdumps/`；restore 目前**只還原 volume 資料**，
  若 volume 是空的可以手動 `zcat pgdumps/foo.sql.gz | podman exec -i <container> psql -U <user>`

---

## Step 6 — 收尾

- `git status` 確認本 repo 沒被動到
- 開 Cockpit：`https://<host-ip>:9090/`
- Cloudflare tunnel 已用回同一個 tunnel ID（backup 內含 credentials JSON），故 DNS
  routes 不需重建。若是全新 tunnel → 見 `~/ubuntu-skills/homelab-deploy/services/cf-tunnel.md`

---

## 對 AI 的補充規則

1. **不要跳步。** 每步都印 `[ok]` / `[fail]`。fail 停下來問人，不要嘗試「fix and continue」。
2. **不要重跑 capture.sh。** capture 會覆寫 host folder 內容 — 只在源機、要記錄新
   狀態時執行。
3. **不要把 `~/.backups/*.tar.zst` 或 `.env` 加進 git。** `.gitignore` 已擋，但如果你
   看到 `git status` 出現這類檔案，先停下確認。
4. **PAT / API key / OAuth JSON** 一律用 `scripts/list-secrets.sh` 蒐集後放在 `~/.homelab/`，
   不寫進本 repo 任何檔案。
