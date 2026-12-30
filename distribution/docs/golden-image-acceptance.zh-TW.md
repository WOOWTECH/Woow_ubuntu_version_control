# 母片驗收清單

> **只限公司內部使用。** 母片裡有內建 Google Antigravity 的 woowtechbot，也有公司私有的程式映像檔。
> 母片檔只能放在公司內部的儲存空間；在 Google 書面同意之前，不可以公開、不可以交給客戶。

每做一次母片都要照這份清單走一遍。每一項都要記錄結果（通過／不通過／沒做）和證據
（指令輸出要把密碼遮掉，或截圖）。全部通過，或老闆書面同意例外，母片才可以使用。
**紀錄裡絕對不要貼密碼、權杖或私鑰**；要比對密碼是否不同時，只比對 `sha256sum` 算出來的指紋。

代號：`<build>` 是做母片的備用機；`<A>`、`<B>` 是用同一份母片燒出來的兩台
（如果只有一台第二號 N100，就燒兩次，兩次的數值都記下來）。例子裡的服務帳號叫 `woow`。
說明文件：[golden-image.zh-TW.md](golden-image.zh-TW.md)。英文版：[golden-image-acceptance.md](golden-image-acceptance.md)。

## A. 準備做母片的備用機

| 編號 | 檢查什麼 | 怎麼檢查 | 怎樣算通過 |
| --- | --- | --- | --- |
| A1 | 硬體 | 備用 N100，內建硬碟至少 256 GB，接有線網路 | 符合 |
| A2 | 全新的 Ubuntu 24.04 桌面版 | `lsb_release -ds`；`dpkg -l ubuntu-desktop-minimal` | 是 24.04、有桌面、沒有手動多裝其他東西 |
| A3 | 服務帳號 | `id woow` | 帳號存在，而且在 `sudo` 群組 |
| A4 | 固定網路位址 | 在路由器上看 | 已幫這台保留固定位址 |
| A5 | 體檢 | `python3 distribution/image/preflight.py` | 顯示 `Preflight passed` |
| A6 | 映像檔材料 | 用 `export-materials.py --target-dir` 或 `--ssh-target` 匯出（見 golden-image.zh-TW.md「做母片那天：私有映像材料怎麼搬」）；在材料目錄執行那一節的 `sha256sum -c` 檢查；`materials.json` 跟審核過版本裡的 `distribution/releases/<版本>/materials.json` 相同 | 每個檔案都 `OK`；兩個檔案完全相同 |
| A7 | 程式版本 | `git rev-parse HEAD`、`git status` | 跟發佈說明寫的版本一樣，而且沒有未存的修改 |
| A8 | 硬碟配置 | `findmnt -n -o SOURCE,FSTYPE /`、`ls /sys/firmware/efi`、`swapon --show`、`lsblk -f /dev/<硬碟>` | 系統分割區是 ext4、直接在分割區上（沒有 `/dev/mapper`）；UEFI 開機；交換空間是檔案（TYPE `file`）；硬碟上只有一個 EFI 分割區（vfat，也是唯一的 FAT 分割區）和唯一一個 ext2/3/4 分割區，也就是系統分割區（沒有另外切 `/home`、`/var` 或 `/boot`），除此之外最多只有一個 BIOS boot 分割區；體檢的 `uefi`、`root-ext4-partition`、`one-ext-partition`、`fat-only-efi-partition`、`no-other-partitions`、`no-swap-partition` 都通過 |
| A9 | 體檢不能被跳過（反向測試，在任何體檢不過的機器上） | `python3 distribution/image/build.py --allow-pending --only mark-build-machine --temporary-sudo` | 顯示 `REFUSED: Preflight refused ...`；沒有產生 `/etc/woow-image/build-machine.json`，也沒有 `/etc/sudoers.d/woow-image-build` |

## B. 安裝

| 編號 | 檢查什麼 | 怎麼檢查 | 怎樣算通過 |
| --- | --- | --- | --- |
| B1 | 先看計畫 | `build.py --dry-run --address <備用機位址>` | 工程師看過計畫；體檢通過 |
| B2 | 安裝完成 | 執行 `build.py ...`（失敗就修好再跑，直到結束） | 最後顯示 `Build steps finished`；正式母片不能有 `[skip]` |
| B3 | 版本驗證 | `release-verify` 步驟和 `verification.json` | `passed: true` |
| B4 | 安裝紀錄 | `~/.local/state/woow-image/build/record.json` | `release_eligible: true`（實驗用的母片要寫下為什麼不是） |
| B5 | 所有程式都健康 | `podman ps -a --format '{{.Names}} {{.Status}}'` | 每個都是 `Up`，沒有 `unhealthy` 或 `starting` |
| B6 | 第一次開機程式已裝但還沒啟用 | `systemctl is-enabled woow-first-boot.service` | 顯示 `disabled`；有 `/etc/woow-image/image.json` |
| B7 | 安裝紀錄檔是私密的 | `ls -l ~/.local/state/woow-image/build/logs` | 只有服務帳號自己能讀 |
| B8 | 暗號紙條已放好 | `plant-canary` 步驟完成；`sudo python3 -m json.tool /etc/woow-image/canary.json`（檔案裡是倒過來寫的暗號：不要把 `needle_reversed` 貼進紀錄） | 檔案存在，有 `needle_reversed` 和六個位置：Podman 密鑰（`podman-secret:`）、設定檔（`~/.config/woow-image-canary/canary.env`）、系統紀錄（`journal:`）、刪掉的容器（`podman-database:`）、安裝紀錄（`build-log`）、root 的檔案（`/var/tmp/woow-image-canary`） |
| B9 | popularity-contest 已移除 | `purge-unneeded-packages` 步驟完成；`dpkg-query -W -f='${Status}\n' popularity-contest` | 步驟記錄為完成；dpkg 說沒有這個套件，或顯示 `not-installed`（不可以是 `installed` 或 `config-files`） |
| B10 | Node.js 20 照版本清單安裝 | `vendor-nodejs` 步驟完成；`dpkg-query -W -f='${Package} ${db:Status-Status} ${Version}\n' nodejs npm libnode109`；`node --version`；`grep -rli nodesource /etc/apt/sources.list /etc/apt/sources.list.d /etc/apt/keyrings /usr/share/keyrings`；第一次開機後在 `<A>` 上再做一次 | 步驟記錄為完成；`nodejs` 的版本和這個版本的 `provenance.json`（`vendor_packages`，`2026.12.30-rc1`、`2026.12.29-rc1` 與 `2026.12.27-rc1` 都是 `20.20.2-1nodesource1`）一樣，`node --version` 顯示它的 `node_version`（`v20.20.2`）；沒有安裝 Ubuntu 的 `npm` 和 `libnode109`（沒有這個套件，或 `not-installed`）；grep 找不到 NodeSource 的套件來源或金鑰（做母片時只安裝檢查過的套件檔）；`<A>` 上也一樣 |
| B11 | MCP 入口元件 | `component-mcp-edge` 步驟完成（`record.json`）；`podman ps --filter name=woow-mcp-edge --format '{{.Status}}'`；`grep -E '^(Image|Pull)=' ~/.config/containers/systemd/woow-mcp-edge.container`；`curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18591/healthz http://127.0.0.1:18590/` | 步驟完成；容器 `Up (healthy)`；服務檔寫的是版本清單裡的映像（`localhost/woow-release/...`）和 `Pull=never`；healthz 回 `200`，入口本身回 `404`（只放行帶 token 的網址）；D1 的 `component-mcp-edge` 通過 |
| B12 | 健康檢查看門狗元件 | `component-hc-watchdog` 步驟完成；`systemctl --user is-enabled podman-hc-watchdog.timer podman-hc-watchdog.path`；`systemctl --user is-active podman-hc-watchdog.timer podman-hc-watchdog.path` | 步驟完成；兩個都是 `enabled` 和 `active`（不加閘門）；D1 的 `component-hc-watchdog` 通過 |
| B13 | Headscale ngrok 通道元件（要帳號） | `component-headscale-ngrok` 步驟完成；`grep -E '^(Image|Pull|Exec|Secret)=' ~/.config/containers/systemd/headscale-ngrok.container`；`ls ~/.config/systemd/user/headscale-ngrok.service.d/`；`systemctl --user show -p ActiveState -p ConditionResult -p ConditionTimestampMonotonic -p DropInPaths headscale-ngrok.service`；`podman secret exists headscale-ngrok-authtoken; echo $?` | 步驟完成；服務檔寫的是版本清單裡的 ngrok 映像和 `Pull=never`，`Exec=` 裡沒有網域；帳號閘門檔 `10-woow-account-gate.conf` 寫著 `headscale-ngrok.ready`，`DropInPaths` 也列出它；`ActiveState=inactive`；裝了 Headscale 時 `ConditionResult=no` 且 `ConditionTimestampMonotonic` 不是 0（開機時被閘門擋下；是 0 表示 systemd 根本沒試著啟動它，F7 會寫「not attempted」）；沒有 ngrok token 密鑰（回傳 1）；D1 和 F7 的 `component-account-gated` 都通過 |
| B14 | Apporo 入口元件（通道要帳號，手機版每台自己裝） | `component-apporo-ingress` 步驟完成；`grep -E '^(Image|Pull|Volume)=' ~/.config/containers/systemd/apporo-cockpit-tunnel.container`；`ls -la ~/.config/apporo-cockpit-tunnel`；`ls ~/.config/systemd/user/apporo-cockpit-tunnel.service.d/`；`podman ps -a --filter name=apporo` | 步驟完成；服務檔寫的是版本清單裡的 woow-cf-tunnel 映像和 `Pull=never`，token 從 `~/.config/apporo-cockpit-tunnel/token` 讀；這個資料夾是空的、權限 `drwx------`；帳號閘門寫著 `apporo-tunnel.ready`；沒有 `apporo-cockpit-tunnel` 或 `apporo-cockpit-pwa` 容器（手機版由每台機器用 `parallel-ingress.py` 自己裝） |
| B15 | woowtechbot 元件（只限內部） | `component-woowtechbot` 步驟完成；`python3 -m json.tool ~/.local/state/woow-release/<版本>/components.json`；`sudo python3 -m json.tool /etc/woow-image/image.json`；`build.py` 最後幾行 | 材料裡有 woowtechbot 映像時：狀態 `running`，`image.json` 有 `internal_only: true` 和 `internal_only_components: ["woowtechbot"]`，`build.py` 印出 `INTERNAL-ONLY image: contains woowtechbot`，`podman ps` 看到 `woowtechbot` 健康。材料裡沒有時：狀態 `not-in-materials`，`internal_only_components: []`，沒有 woowtechbot 的容器或服務檔 |

## C. 清場（seal）

| 編號 | 檢查什麼 | 怎麼檢查 | 怎樣算通過 |
| --- | --- | --- | --- |
| C1 | 桌面已登出 | 從文字畫面（Ctrl+Alt+F3）或 SSH 執行 | 服務帳號沒有登入桌面 |
| C2 | 先看要刪哪些東西 | `sudo python3 distribution/image/seal.py --dry-run` | 清單裡沒有不該刪的檔案，檢查人同意 |
| C3 | 執行清場 | `sudo python3 distribution/image/seal.py --yes-seal-this-build-machine --poweroff` | 報告寫 `mode: build-machine`，`warnings` 是空的或已說明；自動關機 |
| C4 | 在別台會拒絕（反向測試，在測試用虛擬機或燒錄前的第二號機） | 在沒有標記的機器上執行 `sudo python3 distribution/image/seal.py --user woow` | 顯示 `REFUSED`，什麼都沒改 |
| C5 | 清場是最後一個用 SSH 的步驟 | 清場報告裡的 `ssh` 那一行；關機後只在備用機的螢幕或開機隨身碟上操作 | 報告寫著 `off: ssh.service and ssh.socket are masked ...`；清場後沒有再用 SSH 對備用機執行任何指令（D7 會確認封鎖） |

## D. 清場檢查和翻模（備用機用 Ubuntu 開機隨身碟開機）

| 編號 | 檢查什麼 | 怎麼檢查 | 怎樣算通過 |
| --- | --- | --- | --- |
| D1 | 清場檢查 | 用唯讀方式把系統分割區掛到 `/mnt`；`sudo python3 /tmp/woow-image/verify.py static --root /mnt` | `passed: true`；每個 `warn` 都有說明（出貨前必須解決的項目見 D6）；其中包含 `netplan-reset`、`cloud-init-off`、`swap-cleared`、`no-password-hashes`、`removed:podman-database`、`canary-recorded`、`canary-not-in-kept-files`、`not-booted`、`journal-empty`、`no-allow-new-images`、`removed:installer-system-backups`、`removed:native-pi-update-history`、`ssh-masked`、`package-absent:popularity-contest`、`piweb-preview-key-rotation`、`secret-scan`（它的說明會寫有幾個保留的程式資料夾，也就是標成 `skip-program-files` 的保留項目，沒有做金鑰格式掃描；暗號檢查仍然涵蓋它們） |
| D2 | 硬碟使用中時會拒絕（反向測試） | `/mnt` 還掛著時執行 `capture.py capture --dry-run` | 顯示 `REFUSED ... in use` |
| D3 | 翻模計畫 | 卸載後執行 `sudo python3 /tmp/woow-image/capture.py capture --device /dev/<硬碟> --output <隨身硬碟>/woow-golden-<版本>.img.zst --dry-run` | 列出的配置：分割表和 EFI 分割區是 `raw`（原樣複製）、系統分割區是唯一的 `ext`（只複製用到的資料），其餘是 `zero`；`canary_check: true`（真正的暗號搜尋只在正式翻模時做，見 D3b） |
| D3b | 翻模 | 同一個指令拿掉 `--dry-run` | 產生三個檔：`.img.zst`、`.img.zst.sha256`、`.manifest.json`；說明檔寫著 `canary_checked: true`、`canary_found: false`、`seal_state: "sealed"`、`started_since_seal_checked: true` |
| D4 | 檢查母片檔 | `python3 /tmp/woow-image/capture.py verify --image <母片檔>`（如果母片所在的硬碟放不下「硬碟用到的部分再加 1 GiB」的暫存副本，加上 `--work-dir <有空間的資料夾>`） | `passed: true`、`canary_absent: true`、`disk_checked: true`、`seal_state: "sealed"`、`started_since_seal: false`、`boot_traces: []`；母片資料夾和暫存資料夾裡沒有留下 `.woow-verify-*` 檔 |
| D4b | 另外再找一次暗號 | 把說明檔裡 `canary.needle_reversed` 倒過來就是 `<暗號>`；`zstd -dc <母片檔> \| grep -c -a -F '<暗號>'` | 顯示 `0` |
| D5 | 「只限內部」標記 | 打開說明檔（manifest）；看 `capture.py capture` 和 `flash` 印出的訊息 | 寫著 `internal_only: true`；母片裡有 woowtechbot 時（B15），`internal_only_components` 列出 `woowtechbot`，翻模和燒錄都印出 `INTERNAL-ONLY: this image contains woowtechbot`；沒有時這個清單是空的；檔案只放在公司內部 |
| D6 | **對外發佈前必須解決：** snapd 的裝置身分 | 看 D1 輸出裡的 `snapd-device-identity`（只列名稱，不顯示內容） | 公司內部用的母片：`warn` 可以接受，等在真正做母片的機器上實測過重設方法；請記錄下來。對外發佈：只有在 `seal.py` 加上審核過、並在備用機上實測過的重設方法，而且這項顯示 `pass`，或老闆書面同意例外，才算通過；顯示 `warn` 又沒有書面例外，就不能對外發佈 |
| D7 | 母片裡的 SSH 已封鎖（版本設定 `ssh`，預設關閉） | 看 D1 輸出裡的 `ssh-masked`、`ssh-package-kept`、`ssh-host-keys-absent`；卸載前執行 `ls -l /mnt/etc/systemd/system/ssh.service /mnt/etc/systemd/system/ssh.socket` | 三項都 `pass`；兩個檔案都是指向 `/dev/null` 的捷徑 |
| D8 | 母片裡沒有 popularity-contest | 看 D1 輸出裡的 `package-absent:popularity-contest` | `pass` |

## E. 燒到第二台 N100（`<A>` 用開機隨身碟開機）

| 編號 | 檢查什麼 | 怎麼檢查 | 怎樣算通過 |
| --- | --- | --- | --- |
| E1 | 一定要確認（反向測試） | `--confirm-erase` 故意寫另一顆硬碟 | 顯示 `REFUSED`，什麼都沒寫 |
| E2 | 燒錄 | `sudo python3 <隨身硬碟>/woow-image/capture.py flash --image <母片檔> --device /dev/<硬碟> --confirm-erase /dev/<硬碟>` | `raw_sha256_matches: true`、`readback_checked: true` |
| E3 | 燒到比較大的硬碟（有的話） | 燒到比備用機大的硬碟；第一次開機後 `lsblk`、`sudo sgdisk -v /dev/<硬碟>` | 系統分割區延伸到硬碟尾端；`sgdisk -v` 沒有問題；F7 的 `root-fills-disk` 通過 |

## F. 第一次開機（`<A>`）

| 編號 | 檢查什麼 | 怎麼檢查 | 怎樣算通過 |
| --- | --- | --- | --- |
| F1 | 能開機 | 接著網路，從內建硬碟開機 | 出現登入畫面；記下到第一次開機完成花了幾分鐘 |
| F2 | 第一次開機完成 | `sudo python3 /usr/local/lib/woow-image/first-boot.py status` | `first_boot_done: true`、`user_done: true` |
| F3 | 沒有留下臨時權限 | `ls -a /etc/sudoers.d/` | 沒有 `woow-first-boot`、`woow-image-build`、`.woow-first-boot.partial`、`.woow-image-build.partial` |
| F4 | 顯示初始密碼並強制改密碼 | 看登入畫面上的提示，用它登入 | 系統要求設定新密碼；改完可以登入 |
| F5 | 改完後提示消失 | 等 3 分鐘再看登入畫面 | 提示不見了；交機資料裡 `initial_password` 變成 `null` |
| F6 | 交機資料是私密的 | `sudo ls -l /var/lib/woow-image/handover/` | 擁有者是 root，權限 `-rw-------` |
| F7 | 開機後總檢查 | `sudo python3 /usr/local/lib/woow-image/verify.py dynamic --with-release-verify` | `passed: true` |
| F8 | 沒有偷偷下載映像檔 | F7 裡的 `no-image-pulled` | 通過 |
| F9 | 沒網路時第一次開機（選做，重燒一次時做） | 開機前拔網路線；等它等待一陣子後插回；`sudo systemctl restart woow-first-boot.service` | 沒網路時清楚顯示失敗原因；重新啟動後完成；密碼沒有重複產生；記下哪些步驟需要網路 |
| F10 | 硬碟擴大紀錄 | `sudo cat /var/lib/woow-image/first-boot/grow-root.json` | 一樣大的硬碟：`grown: false`、`unused_mib` 很小；比較大的硬碟：`grown: true`、沒有 `problems` |
| F11 | 在做母片的機器上會拒絕（反向測試，在測試用虛擬機或清場前） | 在備用機上執行 `sudo python3 /usr/local/lib/woow-image/first-boot.py identity` | 顯示 `first boot step failed: ... build machine ...`，什麼都沒改 |
| F12 | 帳號設定好後，需要帳號的服務可以啟動 | 設定一個帳號，例如用這台自己的 ngrok 帳號設定 `headscale-ngrok`（用 Headscale 套件的 `scripts/set-ngrok-token.sh` 存 token，在 `~/.config/headscale/headscale.env` 設 `HEADSCALE_NGROK_ENABLED=true`；建立下面的閘門檔後，套件的 `scripts/install.sh` 會照這台的網域產生服務檔並啟動）；用服務帳號執行：`mkdir -p ~/.config/woow-image/accounts && touch ~/.config/woow-image/accounts/headscale-ngrok.ready`、`systemctl --user start headscale-ngrok.service`、`systemctl --user show -p ConditionResult -p ActiveState headscale-ngrok.service`、`ls ~/.config/systemd/user/headscale-ngrok.service.d/`（系統服務：用 sudo 建立 `/etc/woow-image/accounts/<編號>.ready`，再 `sudo systemctl start <服務>`） | `ConditionResult=yes`、`ActiveState=active`；第一次開機的閘門檔 `05-woow-first-boot-gate.conf` 已經不在；只剩帳號閘門檔 `10-woow-account-gate.conf`（條件已經滿足） |
| F13 | 清場紀錄顯示「已開機」 | `sudo python3 /usr/local/lib/woow-image/first-boot.py status`；F7 | `seal_state: "booted"`；F7 的 `seal-state-booted` 通過 |
| F14 | 開過機的硬碟不能翻模（反向測試，F2 之後做） | 正常關機後，`<A>` 改用開機隨身碟開機，插上放母片的硬碟；執行 `sudo python3 <隨身硬碟>/woow-image/capture.py capture --device /dev/<A 的硬碟> --output <隨身硬碟>/must-not-exist.img.zst --min-output-free-gib 0 --dry-run`，再拿掉 `--dry-run` 執行一次 | 兩次都顯示 `REFUSED: This disk has started since it was sealed (seal state 'booted'; found: ...)`，結束碼 2；`<隨身硬碟>/must-not-exist.img.zst` 和 `.partial` 都不存在 |
| F15 | 交給客戶的機器沒有 SSH | `systemctl is-enabled ssh.socket ssh.service`；`ss -ltn 'sport = :22'`；`ls /etc/ssh/ssh_host_*`；F7 | 兩個服務都顯示 `masked`；沒有程式在 22 號連接埠等連線；剛完成第一次開機時沒有主機金鑰檔；F7 裡 `ssh-masked`、`no-ssh-listener`、`ssh-host-keys-absent` 都通過（之後更新 SSH 程式時，套件會產生主機金鑰，但 SSH 仍然封鎖；那時 `ssh-host-keys-absent` 會顯示警告；如果主機金鑰是做母片那台的金鑰，它會判定不合格） |
| F16 | 可以替單一台機器打開 SSH（選做，用測試機，做完要重新燒錄） | 照說明文件「交給客戶的機器不開 SSH」那一節：`sudo systemctl unmask ssh.service ssh.socket`、`sudo ssh-keygen -A`（SSH 仍然關著：`ss -ltn 'sport = :22'` 看不到任何東西）、`sudo systemctl enable --now ssh.socket`；從另一台電腦連線 | 主機金鑰已產生（記下指紋），SSH 可以登入；`verify.py dynamic` 剛好是 `ssh-masked`、`no-ssh-listener` 兩項不合格、`ssh-host-keys-absent` 顯示警告；交給客戶前重新燒錄 |
| F17 | 自動更新會等第一次開機做完 | 第一次開機進行中：`systemctl list-jobs`（這時開始的更新，不管是排程觸發還是用 `sudo systemctl start --no-block apt-daily-upgrade.service` 手動開始，都顯示為 `apt-daily-upgrade.service start waiting`）；做完之後：`systemctl show -p InvocationID -p NRestarts -p Result woow-first-boot.service`、`journalctl -b -u woow-first-boot.service`（啟動一次、沒有停止）、`systemctl show -p InactiveExitTimestamp apt-daily-upgrade.service`、`systemctl is-active apt-daily.timer apt-daily-upgrade.timer`、`cat /etc/needrestart/conf.d/woow-image.conf`；F7 | 更新要等 `woow-first-boot.service` 做完才開始；第一次開機只跑一次，沒有被重新啟動；兩個排程都是 `active` 和 `enabled`；D1 的 `upgrade-hold`、`needrestart-first-boot`、`upgrade-timers-enabled` 通過，F7 的 `upgrade-timers-active`、`upgrade-hold-loaded` 通過 |

## G. 身分和密碼（`<A>` 對 `<B>`、對備用機）

| 編號 | 檢查什麼 | 怎麼檢查 | 怎樣算通過 |
| --- | --- | --- | --- |
| G1 | 機器身分編號 | A 和 B 都看 `cat /etc/machine-id` | 兩台不同；F7 的 `machine-id-new` 通過 |
| G2 | SSH 主機金鑰 | 在 A 和 B 上執行 `ls /etc/ssh/ssh_host_*`；只有保留 SSH 的版本才執行 `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` | 剛完成第一次開機時，A 和 B 都沒有主機金鑰檔（預設不開 SSH）；保留 SSH 的版本：A、B、備用機三者的指紋都不同 |
| G3 | 主機名稱 | `hostname` | `woow-` 加六個字元；A、B 不同 |
| G4 | RustDesk | `sudo rustdesk --get-id` | A、B 的 ID 不同；交機資料裡的密碼可以連線 |
| G5 | 服務密碼 | `podman secret ls --format '{{.Name}}'`，再對每個名稱做 `podman secret inspect --showsecret --format '{{.SecretData}}' <名稱> \| sha256sum`；`sha256sum ~/.local/state/woow-release/*/*password*`；`~/.config/*/*.env` 裡「像密碼的值」（名稱含 PASS、PWD、SECRET、TOKEN、KEY、SALT、AUTH、CRED 或 PRIVATE，看起來像亂數的值，或網址裡的密碼），而且和套件的 `.env.example` 不同的，每個用 `printf %s '<值>' \| sha256sum` | A、B 上的密碼名稱一樣；每個 Podman 密碼的值、每個密碼檔、每個像密碼的設定值，在 A、B 和做母片的備用機上的指紋都不同。不比對整個設定檔：只放設定的設定檔本來就每台都一樣，服務密碼是每台機器各自新建的 Podman 密碼 |
| G6 | Tailscale | `tailscale status` | 顯示未登入 |
| G7 | AI 工具登入 | `ls -a ~ ~/.config`；在 AI 工具和瀏覽器的資料夾裡找登入檔：`find ~/.claude ~/.claude.json ~/.codex ~/.gemini ~/.antigravity ~/.config/antigravity ~/.config/claude ~/.config/openai ~/.mozilla ~/.config/google-chrome ~/.config/chromium \( -name auth.json -o -name .credentials.json -o -name credentials.json -o -name oauth_creds.json -o -name google_accounts.json -o -name auth_tokens.json -o -name logins.json -o -name key4.db -o -name 'Login Data' -o -name Cookies \) 2>/dev/null`；`grep -c -E 'oauthAccount\|primaryApiKey\|customApiKeyResponses' ~/.claude.json` | D1 的 `removed:agent-logins` 通過（母片裡沒有 AI 工具或瀏覽器的資料夾）；`find` 什麼都沒印出來，grep 算出 0（或檔案不存在）。機器自己產生的資料夾沒關係（原生 Pi Agent 會寫 `~/.codex/config.toml`）；有登入檔或登入金鑰就不通過 |
| G8 | 對外通道 | `ls ~/.cloudflared ~/.config/ngrok ~/.config/apporo-cockpit-tunnel` | 不存在或是空的；`headscale-ngrok`、`apporo-cockpit-tunnel` 沒有在跑 |
| G9 | 資料和操作紀錄 | 看桌面、文件、下載資料夾；`cat ~/.bash_history`；Cockpit 備份清單 | 都是空的，沒有備用機的操作紀錄或備份 |
| G10 | 備用機的網路位址 | F7 裡的 `no-build-address` | 通過 |
| G11 | 網路設定檔 | `ls -l /etc/netplan/`、`nmcli -t -f NAME connection show` | 只有 `01-network-manager-all.yaml` 和這台自己建立的設定；沒有備用機的 Wi-Fi 或有線網路名稱 |
| G12 | 密碼 | 第一次登入前後執行 `sudo passwd -S woow` | 改密碼後顯示 `P`；母片的 D1 `no-password-hashes` 通過 |
| G13 | 交換空間 | `swapon --show` | 交換空間有在用；母片的 D1 `swap-cleared` 通過 |

## H. 每個應用程式都能用（`<A>`）

從 Cockpit 的應用程式頁（`https://<A 的位址>:9090`，用服務帳號登入）一個一個打開。
第一次開機產生的各程式管理員帳密，在服務帳號的 `~/.config/<程式名稱>/` 檔案裡，只在機器上查看。

| 編號 | 應用程式（容器） | 怎麼檢查 | 怎樣算通過 |
| --- | --- | --- | --- |
| H1 | Cockpit（平台） | 登入；打開應用程式頁 | 每個程式的連結都在而且打得開 |
| H2 | Home Assistant（homeassistant、homeassistant-mcp、homeassistant-matter） | 用這台的管理員登入；設定 > 裝置與服務 | 打得開；MQTT 已連到本機 EMQX；Matter 伺服器在跑；MCP 容器健康 |
| H3 | EMQX（woow-emqx、woow-emqx-entrance） | 用這台的密碼登入儀表板 | 打得開；用戶端清單看得到 Home Assistant |
| H4 | n8n（n8n、n8n-worker、n8n-webhook、n8n-runners、n8n-worker-runners、n8n-postgres、n8n-valkey） | 建立擁有者或登入；做一個手動測試流程並執行 | 執行成功；七個容器都健康 |
| H5 | LiteLLM（litellm、litellm-postgres） | `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:4000/health/liveliness`；登入管理頁 | 顯示 `200`；能登入；沒有任何 AI 供應商金鑰 |
| H6 | Hermes（hermes-agent、hermes-postgresql、hermes-redis） | 打開 Hermes 頁面 | 打得開；客戶加金鑰之前沒有任何供應商金鑰 |
| H7 | Open Design（open-design、open-design-mcp、open-design-nginx、open-design-terminal） | 打開頁面；打開終端機 | 打得開；四個容器都健康 |
| H8 | Omnigent（omnigent-server、omnigent-runner、omnigent-postgres） | 打開頁面；Pi 顯示已連到本機 Omnigent | 打得開；runner 已連線 |
| H9 | Nextcloud（nextcloud-app、nextcloud-db、nextcloud-redis、nextcloud-gateway、nextcloud-office） | `curl -s http://127.0.0.1:18081/status.php`；登入；用 Nextcloud Office 新增文件打一行字 | 顯示 `"installed":true`；文件能開啟和存檔 |
| H10 | Odoo（odoo18-web、odoo18-db、odoo18-gateway） | 打開 `/web/login`；用這台的管理員登入 | 打得開；能登入 |
| H11 | Headscale（headscale、headplane、headscale-entrance；headscale-ngrok 要帳號） | 打開 Headplane | 打得開；`headscale-ngrok` 沒有在跑 |
| H12 | Cloudflare 通道管理頁（woow-cf-tunnel） | 打開頁面 | 打得開；沒有設定任何通道 |
| H13 | code-server | 打開頁面；用這台的密碼登入 | 編輯器打得開 |
| H14 | MCP 管理（9 個 `*-mcp-admin` 容器） | `podman ps --filter name=mcp-admin` | 9 個都健康；權杖檔的指紋在 A、B 上不同 |
| H15 | MCP 入口（woow-mcp-edge） | `podman ps --filter name=woow-mcp-edge`；`python3 -m json.tool ~/.local/state/woow-image/steps/mcp-edge-tokens.json`（只有指紋，不會有 token） | 健康；每個裝好的 MCP 產品都是 `present`、有指紋、`build_value: false`；A、B 兩台的指紋不同（同一份母片用同一個鹽，所以可以比）；F7 的 `component-mcp-edge-tokens` 通過 |
| H16 | Cockpit 手機版（woow-cockpit-pwa；apporo-cockpit-pwa 每台自己裝；apporo-cockpit-tunnel 要帳號） | 打開手機版頁面；`podman ps -a --filter name=apporo` | 打得開；只有裝了自己 Apporo 入口（`parallel-ingress.py`）的機器才有 `apporo-cockpit-pwa`；`apporo-cockpit-tunnel` 沒有在跑 |
| H17 | woowtechbot（只限內部，母片裡有它時：B15） | 打開頁面 | 打得開；沒有帶著備用機的 Google 登入；母片裡沒有它時，機器上也沒有 woowtechbot 的服務檔（F7 的 `component-woowtechbot` 通過） |
| H18 | Pi Web 和閘道 | 在區網打開 Pi Web；用這台的密碼登入 | 打得開；Pi 版本跟清單的 `native_pi_version` 一樣；對外和 VPN 閘道保持關閉 |
| H19 | 備份 | Cockpit 備份頁；做一次測試備份 | 清單列出各程式；產生這台自己的備份金鑰（A、B 指紋不同） |
| H20 | 健康檢查看門狗 | `systemctl --user is-active podman-hc-watchdog.timer podman-hc-watchdog.path` | 兩個都是 `active`；F7 的 `component-hc-watchdog` 通過 |
| H21 | RustDesk | 從另一台電腦用交機資料裡的 ID 和密碼連線 | 連得上 |
| H22 | Tailscale | `tailscale status` | 已安裝、未登入 |

## I. 重新開機測試（`<A>`）

| 編號 | 檢查什麼 | 怎麼檢查 | 怎樣算通過 |
| --- | --- | --- | --- |
| I1 | 服務會自己回來 | `sudo reboot`；等 10 分鐘；`podman ps -a` | 不需帳號的容器全部啟動而且健康 |
| I2 | 第一次開機不會再跑 | `journalctl -b -u woow-first-boot.service` | 因條件不符被略過；交機資料沒有新密碼 |
| I3 | 總檢查還是通過 | `sudo python3 /usr/local/lib/woow-image/verify.py dynamic` | `passed: true` |

## J. 退回舊版和重新燒錄

| 編號 | 檢查什麼 | 怎麼檢查 | 怎樣算通過 |
| --- | --- | --- | --- |
| J1 | 保留上一版母片 | 上一版 `.img.zst` 和說明檔在公司內部；`capture.py verify` | 通過 |
| J2 | 重新燒錄 | 把同一份母片再燒一次到 `<A>` | 第一次開機重新執行；身分和密碼都換新（G1 到 G5 跟第一次不同） |
| J3 | 客戶資料提醒 | 交機說明 | 有寫明：重燒會清掉整台機器，要先用 Cockpit 備份 |

## K. 簽名

| 角色 | 姓名 | 日期 | 結果 | 備註 |
| --- | --- | --- | --- | --- |
| 製作人（做 A 到 E） | | | | |
| 驗收人（做 F 到 J） | | | | |
| 老闆（同意使用；確認只在公司內部使用） | | | | |
