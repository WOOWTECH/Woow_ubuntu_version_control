# 雙品牌 Cockpit 材料鎖

新版 main 採用 **base_rc1 + common brand layer**。woowtech／apporo 共用同一個整機引擎、硬體方案、同一份版本鎖的全部容器、映像內容鎖、服務 ID、資料路徑及 Secret 名稱，兩份品牌 profile 必須預設同一個新 Cockpit 材料鎖／commit／tree。woowtech 仍是首次安裝預設品牌；兩品牌使用相同 UI engine 與功能提交。此目錄不取代或修改歷史 rc1 的 lock/materials/tag；精確重現舊版請在獨立 checkout 使用 `v2026.11.15-rc1` 及該版文件。

兩份 profile 已共同預設 [2026.12.30-rc1-dual-brand.json](2026.12.30-rc1-dual-brand.json)（版本 `2026.12.30-rc1`；Cockpit 來源與上一版 [2026.12.29-rc1-dual-brand.json](2026.12.29-rc1-dual-brand.json) 相同，那一份只配 `plan --release 2026.12.29-rc1`），Cockpit 來源為 release 2026.12.28.1 合併到 main 的 commit `6c24bd78f4abce4fdd062e6e697bec2a6aac3e45`（tree `902bcf94deb8a1aa1659a903dbed33319f508887`，與 release 分支 `release/2026.12.28.1` 的 `2987656fe0dd114390d9c3679be267f09bd95625` 相同），也就是參考機器 2026-12-29 起安裝的版本。上一版的 [2026.12.27-rc1-dual-brand.json](2026.12.27-rc1-dual-brand.json)（版本 `2026.12.27-rc1`）Cockpit 來源為 release commit `457111554ef10b6ded26b2e901394637082fb87f`（2026.12.12.2，以同一 tree 合併到 main 的 `6cb2ca08b58e2d4d27f44c7518c0da51796421b4`），只配 `plan --release 2026.12.27-rc1`。之前的 [2026.11.17-dual-brand.json](2026.11.17-dual-brand.json) 只配 `2026.11.15-rc1` 的 plan，其 Cockpit 來源為 `13e95399bbce924cf9e1ed96a92b39a31db51fae`，包含 [PR16 排程備份](https://github.com/WOOWTECH/Woow_cockpit/pull/16)、[PR17 雙品牌](https://github.com/WOOWTECH/Woow_cockpit/pull/17) 與 [PR19 並行入口](https://github.com/WOOWTECH/Woow_cockpit/pull/19)，兩品牌使用同一 renderer、素材介面、備份引擎、PWA 與 Pi gateway。預設 WOOW 與 Apporo 的 plan 都選擇 production 來源。

可選的[Apporo 並行入口](../docs/parallel-brand-ingress.md)使用獨立 wrapper 與 staging，不更新主要 `brand.json`。共同後端、實機 UI／Pi／排程頁及入口回退已有驗收結果；[新外網入口待完成項目](../docs/parallel-brand-ingress.md#驗證範圍與待完成項目)另列。本材料鎖已固定合併至 main 的 PR19 來源，包含並行入口 installer。

## 介面

```bash
# 純讀取計畫，不建立設備 state、不呼叫 sudo/Podman。
python3 distribution/installer/woow-release.py plan
python3 distribution/installer/woow-release.py plan --brand apporo

# 正式品牌切換：只在已由本 distribution 管理的隔離驗收設備執行。
python3 distribution/installer/woow-release.py brand --brand apporo

# 開發：來源須已 commit 且工作樹乾淨；不要求已合併上游 main。
python3 distribution/installer/woow-release.py plan --brand apporo \
  --development --cockpit-source /path/to/clean-cockpit-checkout

# 僅在獨立驗收設備執行：已由這份 distribution 管理的完整設備。
python3 distribution/installer/woow-release.py brand --brand apporo \
  --development --cockpit-source /path/to/clean-cockpit-checkout
```

`brand` 會安裝 Cockpit 呈現與 PWA；設備有 Pi 入口（`~/.config/woow-release/pi-entrance.json`）時，以固定的 `pi-web-integration/deploy.py` 用同一模式（cloudflare 或 vpn）重新產生 Pi 入口，沒有入口的設備不安裝。舊的 LAN／VPN 閘道已由上游退役，不再更新或重啟。然後執行原有完整 runtime `verify`。它不重跑應用安裝、帳號 bootstrap、Secret 生成，也不重設現有 `cockpit.conf` 或 service owners。它不是任意既有主機的升級工具。`--development` 只適用 `plan` 與 `brand`，不能搭配完整 `apply` 或繞過正式 `verify`。

來源複製到 `~/.local/state/woow-release/<版本>/branding/<mode>/<commit>/`，不修改提供來源的 checkout，也不覆寫歷史 `sources/Woow_cockpit`。省略 `--brand` 時使用已有 receipt 的品牌，否則是 woowtech。已有開發 receipt 時，重新套用須再次明確提供開發來源或正式材料鎖。

## 正式 pin

已提交的共同材料鎖內容如下：

```json
{
  "schema_version": 1,
  "base_release": "2026.11.15-rc1",
  "base_lock_sha256": "2cf7665543b030371f58ccce0f0706cc031f9b2015925f153e10452d223b05de",
  "brands": ["woowtech", "apporo"],
  "cockpit": {
    "repository": "https://github.com/WOOWTECH/Woow_cockpit.git",
    "commit": "13e95399bbce924cf9e1ed96a92b39a31db51fae",
    "tree": "170b3dd3b61ae6ce3154ac71a8bf78ca04eed533",
    "main_commit": "13e95399bbce924cf9e1ed96a92b39a31db51fae",
    "interface_version": 1
  }
}
```

同一份鎖必須支援兩品牌；Git tree 同時釘選程式與素材。安裝器檢查：基底鎖一致、JSON 未偏離本倉庫 HEAD 的已提交內容、來源 repository 固定、完整 commit/tree 一致，且來源 commit 是已釘選 main commit 的祖先，後者仍在取得的上游 `origin/main` 中。未合併 PR 可以使用明確開發模式驗證，不能藉手寫 lock 變成正式材料。

PR19 已合併至上述 main commit／tree，最終 CI 通過 1088 項 Python 測試（含 32 項部署測試）、13 項 Pi 測試、每品牌 79 項備份 UI 情境與兩品牌 PWA fixtures。實機 UI、Pi／SSE、主題及入口安裝／回退已完成驗收；範圍與外網限制見 [Cockpit 驗收紀錄](https://github.com/WOOWTECH/Woow_cockpit/blob/13e95399bbce924cf9e1ed96a92b39a31db51fae/docs/parallel-ingress-validation-20261117.md) 與[並行入口說明](../docs/parallel-brand-ingress.md#驗證範圍與待完成項目)。

```bash
sha256sum distribution/releases/2026.12.30-rc1/lock.json
git -C /path/to/cockpit rev-parse HEAD 'HEAD^{tree}'

# 兩品牌 profile 已設定共同預設；亦可明確指定同一份鎖。
python3 distribution/installer/woow-release.py plan --brand apporo \
  --brand-lock distribution/brand-materials/2026.12.30-rc1-dual-brand.json
python3 distribution/installer/woow-release.py apply --brand apporo \
  --brand-lock distribution/brand-materials/2026.12.30-rc1-dual-brand.json \
  --materials /path/to/authorized-materials/images --address <LAN-IPv4>
```

`distribution/brands/{woowtech,apporo}.json` 的 `material_lock` **同時設為同一檔名**，後續更新也必須保持一致；不能讓新版 woowtech 留在舊 Cockpit、apporo 使用新 Cockpit。這是 rc1 基底加共同品牌層，不能宣稱歷史 `v2026.11.15-rc1` 已包含 Apporo 或沿用其驗收結論。`plan` 的 ready 表示本地材料選擇有效，實際上游來源 provenance 在安裝前檢查；計畫不是 runtime 驗收證據。

## 排程與來源 overlays 相容性

這份來源包含共同的備份排程功能，並非只有 CSS／標誌變更。`brand` 呼叫完整 Cockpit installer，會安裝固定的 `woowtech-cockpit-backup-schedule.timer`／`.service`，沿用 PR16 的語義：未 masked 的 timer 若 disabled 或 inactive，會 `enable --now`；已有 active timer 在備份套件檔案更新期間暫停，完成後恢復。即使檔案已是最新版，重跑仍會啟用被停用的 timer；masked 狀態保留。不可把切品牌描述成保留 disabled／stopped timer 狀態。

installer 不覆寫既有 `schedule.json`、`retention.json`、排程 state、archives 或 keys；沒有 schedule 設定時預設關閉排程備份。既有啟用排程會由 timer 繼續檢查並依設定執行。timer 狀態已用固定來源函式與記憶體 runner 重現，未操作主機服務。這次不新增備份引擎 overlay，也不更改兩品牌的排程行為。

既有 overlays 仍相容：held-package 判斷與備份 tools/order 41 已在上游，兩個補丁會直接返回；PWA 的唯一 Image 與固定 ContainerName 仍可鎖定版本鎖的 image ID／`Pull=never`。Pi 入口改由固定的 deploy.py 安裝，不再改寫 gateway unit 或替換 Node 路徑；cloudflare 模式需要設備的 `/usr/bin/node` 為 20 以上，母片由建置步驟 `vendor-nodejs` 安裝版本鎖記錄的 NodeSource nodejs 20.20.2-1nodesource1（`provenance.json` 的 `vendor_packages`）。既有資料路徑、服務 ID、Secrets 和容器映像鎖未因品牌改名。

## 品牌切回與回退範圍

已套用雙品牌的設備，使用同一份 production pin 協調切回 WOOW：

```bash
python3 distribution/installer/woow-release.py brand --brand woowtech \
  --brand-lock distribution/brand-materials/2026.12.30-rc1-dual-brand.json
```

這會同步 Cockpit、PWA 與 Pi 呈現並重新驗證，保留應用資料與網路設定，timer 依上述 installer 語義處理。Cockpit `scripts/manage.py rollback` 還原其 journal 管理的檔案（包含 brand.json）及該交易涵蓋的 timer 狀態；它不會回復 PWA 產物或 Pi 入口的檔案。單獨使用該低階回退後，仍須依回復品牌 refresh PWA，並用 deploy.py 重新產生 Pi 入口；完整品牌切回請使用上述 distribution 動作。

## Receipt 與驗證

`brand.json` 位於原有 release state，記錄品牌、development/production、base lock SHA、材料鎖 SHA、來源 commit/tree、已審查 source overlays 與 installing/applied 狀態；不記錄任何帳密。來源 overlays 限既有兩項 Cockpit 相容補丁，以及 PWA Quadlet 的**版本鎖 image ID／Pull=never**。來源漂移會拒絕續跑或驗證，不自動刪除 stage 掩蓋異常。

`verify` 保留原先容器 image IDs、健康、原生 CLI、套件、服務與 HTTP 檢查，另外檢查：

- receipt 與材料鎖／來源 commit/tree／來源 overlays 一致。
- Cockpit 的 managed-file journal 通過，安裝的 `brand.json` ID 正確。
- 設備有 Pi 入口時，deploy.py 以同一設定產生的每個檔案都與已安裝檔案一致，模式與 Cockpit 記錄的相同，入口服務（public 閘道或 `woow-pi-vpn-proxy`）正在執行；沒有入口時只確認舊 LAN／VPN 閘道沒有執行。
- PWA Quadlet 與固定映像相符；用同一個固定 renderer 產生的 manifest、圖示、nginx 設定與已安裝檔案逐項一致。

開發模式報告保留 `runtime_passed`，但 `release_eligible: false`、`passed: false`。開發 `brand` 動作僅在 runtime 檢查通過時退出 0；一般 `verify` 仍退出非零，避免把開發檢查當成正式交付。正式模式的任一原有 runtime 或新增品牌檢查失敗都不能通過。

素材與 browser matrix 由 Cockpit/PWA/Pi 分工驗證；本 distribution 的測試不代替隔離 VM 安裝、重啟、實際備份還原與跨品牌 UI 驗收。

測試把未配置／legacy 情境放在獨立 fixture 或 profile mock；正式 plan 允許唯讀 `git show HEAD:distribution/brand-materials/...` 檢查已提交材料，禁止安裝與網路命令。兩品牌的預設 plan 必須選到同一材料鎖與來源 commit/tree。
