# 全新安裝驗收，2026-12-27（版本 2026.12.27-rc1）

[English](fresh-install-2026-12-27.md)

版本鎖 [2026.12.27-rc1](../../releases/2026.12.27-rc1/lock.json) 裡的每個 Podman 套件，加上
2026-12-27 當天合併的提交，都各自在一台**全新的 GitHub 託管 runner**（Ubuntu 24.04.5 LTS，x86_64）
上，照套件文件寫的安裝方式、在版本鎖記錄的提交（或下表寫明的合併提交）安裝，再做檢查。
工作流程：[`.github/workflows/fresh-install-e2e.yml`](../../../.github/workflows/fresh-install-e2e.yml)；
測試工具和每個套件的設定：[`distribution/ci/fresh-install/`](../../ci/fresh-install/)。

## 每個 job 做什麼

1. **準備**（`prepare-runner.sh`）：rootless Podman `4.9.3+ds1-1ubuntu0.2`（版本鎖記錄的版本）、
   netavark、aardvark-dns、`systemd --user` 底下的 Quadlet，開啟 linger。使用者的 systemd 沒在跑、
   沒有 Quadlet、網路後端不是 netavark，或 runner 上已經有容器或 Quadlet 單元，job 就停下來。從 head
   `deebc1f891ea` 起，Podman 套件版本不完全等於版本鎖、容器儲存不在預設路徑，或 cgroup 不是 v2 加 systemd
   管理，也會停下來；之前的 head 只把這三項記成事實，第 1 到 5 輪全部 29 個 job 記錄的三項都符合。從 head
   `666b035f6b23` 起，netavark `1.4.0-4` 和 aardvark-dns `1.4.0-5` 也一定裝成這兩個版本（參考機在跑的版本），
   版本不同就停下來；之前這兩個套件沒有鎖版本，第 2 到 6 輪記錄的都是這兩個版本，第 1 輪沒有記錄。
2. **映像**（`seed-images.py`，必要步驟 `seed-images`）：版本鎖記錄的公開映像一律**用鎖定的
   digest** 拉取，映像 ID 必須和版本鎖相同。版本鎖記錄為「從公開 repo 在本機建置」的映像，由套件
   自己的安裝流程在 job 裡從鎖定的提交建置。私有映像一個都不拉。
3. **安裝**（必要步驟 `install`；套件 README 說第一次執行只寫出 env 檔的，另有
   `install-first-run`）：套件的 `scripts/install.sh`，最後會跑套件自己的 `tests/smoke.sh`
   （MCP 管理器則是 `products/deploy/manage.sh <product> install`，最後跑
   `manage.sh <product> smoke`）。
4. **最基本的實際檢查**（`checks.py`，步驟「Minimal real checks」）：每個 Quadlet 單元都是
   active；每個容器都在跑，有健康檢查的必須是 healthy；用 digest 拉的容器跑的必須正好是版本鎖的
   映像 ID；每個對外的 TCP 埠都能連線；健康檢查網址回應列出的狀態碼；已啟用的 timer 和 path 都是
   active；沒有失敗的使用者單元。
5. 帳密由套件自己在 job 裡產生。從 head `666b035f6b23` 起，每個值的每一行都各有一個 `::add-mask::`
   （看起來像帳密的 `key = value` 的值和 CSV 欄位也是）；遮蔽登記完成之前，守門程式不讓其他任何內容出現在
   主控台；`public-logs.sh` 是一輪結束後手動執行的工具（不會自動執行），用來檢查那一輪的公開 job 日誌；日誌檔在印出或保留之前先清掉這些值。從 `fb7658db9be5` 起，網址裡的密碼不論在哪個鍵底下都有自己的遮蔽；清除失敗（或沒有完成）時不印出、也不保留任何日誌；從 `8b4ada82eb96` 起，單行 JSON 或 YAML 裡的網址也會取出不帶標點的值本身。到
   `fea0b2c5630b` 為止，多行的值沒有正確遮蔽：見下方「第 1 輪有四份公開日誌含拋棄式帳密」。

只有所有必要步驟都結束碼 0、而且檢查沒發現問題，job 才算通過（見
[測試工具說明](../../ci/fresh-install/README.md)的「How a job passes」）。

**第 1 輪用的測試工具比那裡描述的弱**（head `29afd835c142`）：`packages.json` 對 emqx-lock 和 emqx-main
的 `:18083`、opendesign 的 `/api/health`、cf-tunnel 的 `:18000` 接受任何 HTTP 狀態碼；env 檔的修改（n8n、
homeassistant）不是步驟，所以沒有檢查結果；沒有「必要的安裝步驟有跑」的檢查；`summarize.py` 一律以 0 結束
（第 1 輪有兩個 job 失敗，summary job 卻是綠的）；`k8s-no-cluster.sh` 結尾有 `|| true`；runner 準備的條件只有
記錄、沒有強制。第 1 輪記錄下來的資料符合最終的標準：那四個網址都回 200，通過的 16 個 job 的必要安裝步驟都是
結束碼 0，`install-k8s` 結束碼 0（所以 `k8s-no-cluster.sh` 沒有執行），n8n 的 smoke 顯示 queue 模式加上 worker
和 webhook 處理器，18 個 job 都符合準備條件。有兩件事無法確認：Home Assistant 的修改 `HA_PRIVILEGED=false` 和
`HA_TZ=Asia/Taipei` 是否生效（**未驗證**），以及重啟次數（沒有記錄 `NRestarts`）。這部分沒有重跑。

## 結果

- 第 1 輪：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803>（head `29afd835c142`）：18 個 job，16 個通過。
- 第 2 輪：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663>（head `05625055b3f3`）：只跑第 1 輪失敗的兩個套件，omnigent 分別在 3 台全新
  runner 上跑；其他 16 個不重跑。
- 第 3 輪：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52116532646>（head `cb20ce950b00`）：omnigent 發現背後的 DNS 加入實驗，以及再跑一次
  hc-watchdog，當作該 head 測試工具修改的端到端檢查。job 通過；這一輪的 summary job 失敗是測試
  工具的錯（只有一個 job 時，download-artifact 解開的位置比多個 job 時高一層，summary 把通過的
  job 列成缺少結果），已在 `63fd1973441c` 修好。
- 第 4 輪：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315>（head `63fd1973441c`）：omnigent 再跑 4 台全新 runner，並在它的容器裡放
  名稱解析探測（診斷資料；結果仍由 install 步驟決定）。
- 第 5 輪：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52120121946>（head `817a4cf684ee`）：omnigent 發現背後的 bridge MAC 實驗；沒有重跑任何套件。
- 第 6 輪：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52122509044>（head `deebc1f891ea`）：在另一台全新 runner 上再跑一次 bridge MAC 實驗，同時端到端檢查
  更嚴格的 runner 準備步驟（通過：Podman = 版本鎖、預設儲存路徑、cgroup v2 加 systemd）。
- 第 7 輪：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52135114934>（head `666b035f6b23`），非作者驗收之後的修正輪：遮蔽自我測試（`experiment:mask`）和新的
  項目 emqx-backport。兩者都通過，summary job 也通過。這一輪是紅的，只是因為它的 [public-logs job](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52135114934/job/161214363131)：它用自己的 token 拿不到這一輪自己、已經結束的 job 的日誌（每個 job 試 6 次、間隔 10 秒），所以找不到 collect 步驟。同樣的檢查在這一輪結束後手動執行（`public-logs.sh 52135114934`），兩份 job 日誌都通過；之後這個 job 從 workflow 移除，這項檢查改成一輪結束後手動執行的工具，不是自動的步驟（見測試工具說明）。
- 第 8 輪：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52149627094>（head `fb7658db9be5`），2026-12-28 的細修輪：因為 `collect.sh` 和 `credentials.py` 改了（清除日誌檔失敗時一律不放行；網址裡的密碼不論在哪個鍵底下都有自己的遮蔽），所以再跑一次遮蔽自我測試（`experiment:mask`），這次加上網址形狀和一次會失敗的檔案清除。通過；沒有跑任何套件。
- 第 9 輪：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52155067962>（head `8b4ada82eb96`），非作者驗收之後細修的修正輪：因為 `credentials.py` 改了（單行 JSON 或 YAML 裡的網址，查詢參數取出的是值本身，不再帶著後面的 JSON 標點），`mask-check.py` 也改了（檔案清除失敗的檢查更嚴格），所以再跑一次遮蔽自我測試，這次加上一個單行 JSON 的 secret。通過；沒有跑任何套件。
- 第 10 輪：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52163283028>（head `91981a4ca383`），2026-12-28：因為 `credentials.py` 改了（從網址取出的值不再帶著 JSON 標點或結尾的反斜線；寫在 JSON 字串裡、帶跳脫字元的網址，也會把跳脫還原後再讀一次），所以再跑一次遮蔽自我測試，這次加上一個「JSON 字串裡又放一段 JSON」的 secret。通過；沒有跑任何套件。

有兩輪重跑了已經通過的項目，各用一台 runner：第 3 輪的 hc-watchdog，用來端到端檢查該 head 的測試工具修改
（安裝步驟檢查、recipe 檢查和主機名稱清除會影響每個 job）；第 6 輪的 bridge MAC 實驗，用來在另一群 runner 上
取得第二份樣本，並端到端檢查更嚴格的 runner 準備步驟。第 7 輪沒有重跑任何已通過的項目：遮蔽的修正由自我測試
和一個新項目來檢查。第 8、9、10 輪也沒有：每一輪重跑自我測試，都是因為它檢查的程式改過了。`run-only.txt` 什麼都沒選的 head
（只改文件，例如 52137742853、52150304044 和 52156044598）只跑了 plan job，而它什麼都沒選，這裡也不編號。

| 套件（job） | Repo | 提交 | 結果 | Job | 證明它的步驟 |
| --- | --- | --- | --- | --- | --- |
| n8n | Woow_podman_n8n | `0c8ac412d0aa`（版本鎖） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529096) | install-first-run、install（smoke：「all checks passed」；queue 模式加 webhook 處理器，7 個容器）、檢查 |
| emqx-lock | Woow_podman_emqx | `937ab4b15fb7`（版本鎖） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529087) | install（`--without-ngrok`，smoke）、檢查（5 個 broker 埠，儀表板 200） |
| emqx-main | Woow_podman_emqx | `25a2352d24a7`（2026-12-27T12:15Z 的 main 最新提交；14:17Z 再查仍是最新） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529162) | install（smoke）、settings-engine（`scripts/settings.py get`：引擎版本等於套件內附的引擎版本）、檢查 |
| emqx-backport | Woow_podman_emqx | `937ab4b15fb7`（版本鎖）加上 `a0f1eac0f295` 的清理指令，作為有記錄的回移（第一版映像裡 EMQX 這個單元的出貨組合：只是映像的一部分，不是整個映像） | **通過** | [第 7 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52135114934/job/161213252557) | backport（檢查 blob；在 `[Service]` 後加上那一行）、install（smoke）、backport-in-unit（安裝後的 `emqx.container` 裡那一行出現一次、緊接在 `[Service]` 後，產生的 `emqx.service` 裡也出現一次）、leftover-joiner（留下的 broker 加上依附它的 entrance 容器：沒有那一行時 `emqx.service` 啟動失敗，結束狀態 125，殘留容器還在；有那一行時兩個 unit 都啟動、兩個容器都健康；smoke 16 項通過、0 項失敗、1 項警告：套件自己註明 `podman inspect` 會顯示 env 類型的儀表板 secret）、檢查 |
| homeassistant | Woow_podman_homeassistant | `b0de21826827`（版本鎖 = PR #7 合併） | **通過**（用替代映像） | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529147) | install-first-run、install（`--with-matter --without-mcp`，smoke）、檢查（`/manifest.json` 200） |
| litellm | Woow_podman_litellm | `a8e6d748b2ae`（版本鎖） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529077) | install（映像從鎖定提交建置，smoke）、檢查（`/health/liveliness` 200） |
| hermes | Woow_podman_hermes | `4fb676c93285`（版本鎖） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529120) | install（`--no-llm`，映像在 job 裡建置，smoke）、檢查（`/health` 200） |
| nextcloud-lock | Woow_podman_nextcloud | `19a76095e00f`（版本鎖） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529166) | install-first-run、install（smoke）、檢查（`/status.php` 200）；僅供記錄：Office 管理路徑在閘道沒有被擋（回 302、401、403、400，一個 404） |
| nextcloud-284266 | Woow_podman_nextcloud | `284266aa33c1`（maint/image-v1，PR #13 合併） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529097) | install-first-run、install（smoke）、office-admin-console（必要：7 個管理路徑都回 404，2 個編輯路徑回 200）、檢查 |
| odoo | Woow_podman_odoo | `c578b8ab9d7d`（版本鎖） | **通過**（套件預設映像） | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529129) | install（開啟閘道，smoke）、檢查（`/web/health` 200，閘道 `/nginx-health` 200） |
| omnigent | Woow_podman_omnigent_package | `fa10bbb585e2`（版本鎖） | **失敗：套件缺陷 1**（第 1、2 輪的 4 台全新 runner 中有 3 台第一次安裝失敗，第 4 輪的 4 台都沒有失敗，那一輪也在 runner 容器裡探測；照文件再跑一次每次都通過） | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529187)（失敗）；第 2 輪：[omnigent-1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582494)（通過）、[omnigent-2](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582474)（失敗）、[omnigent-3](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582557)（失敗）；第 4 輪（加了名稱解析探測）：[omnigent-1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315/job/161157396287)、[omnigent-2](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315/job/161157396253)、[omnigent-3](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315/job/161157396280)、[omnigent-4](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315/job/161157396188)（全部通過） | install（以第一次執行為準）、diagnose 和 install-rerun（僅供記錄：再跑一次後 smoke 17 項通過、0 項失敗） |
| opendesign | Woow_podman_opendesign | `ba19a59e73a8`（版本鎖） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529178) | install（`WOOW_OD_PASEO=off`，映像在 job 裡建置，smoke）、檢查（`/api/health` 200） |
| headscale | Woow_podman_vpn_headscale_package | `f580cf123a0f`（版本鎖） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529126) | install（headscale 和 headplane 在 job 裡建置，smoke）、檢查（`/health` 200） |
| code-server | Woow_podman_code_server_package | `e7dbbea1a184`（版本鎖） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529144) | install（`--no-build`，用 digest 拉的鎖定映像）、smoke-full（不加 `--quick` 的 `tests/smoke.sh`）、檢查（`/healthz` 200） |
| cf-tunnel | Woow_cloudflare_tunnel_webgui | `e6226c53db2c`（版本鎖） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529158) | install-first-run、install（映像在 job 裡建置，smoke）、檢查（網頁介面 200） |
| mcp-admins | Woow_podman__mcp_server | `a63ba8574a8d`（版本鎖記錄的 8 個管理器的建置提交） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529168) | build-images（從鎖定提交建置 8 個管理器映像）、install-headscale、-emqx、-hermes、-n8n、-litellm、-nextcloud、-opendesign（各自 `manage.sh install` 加 smoke）、install-k8s（直接通過）、檢查（8 個管理器都 healthy） |
| mcp-odoo-admin | Woow_podman__mcp_server | `b17fa3d7e4b4`（版本鎖記錄的 Odoo 管理器建置提交） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529252) | build-images、install-odoo（`manage.sh install` 加 smoke）、檢查 |
| mcp-edge | Woow_podman_mcp_edge | `988662a51e66`（版本鎖 = PR #1 合併） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529222) | install（smoke：邊緣閘道的路由規則）、檢查（`/healthz` 200） |
| hc-watchdog | Woow_podman_hc_watchdog | `f232c9fe6d15`（版本鎖 = PR #1 合併） | **主機上已有容器時通過；完全沒有容器時失敗（套件缺陷 2）** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529289)（失敗：空的 runner）、[第 2 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582466)（通過）、[第 3 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52116532646/job/161151371694)（通過） | empty-host-dry-run（僅供記錄，結束碼 1：重現缺陷 2）、workload-container（一個有健康檢查的容器）、install（smoke：「socket ok; 1 running containers with a healthcheck, 1 healthcheck timers」）、heal-test（看門狗修好被換掉的私有 socket：daemon-reexec、socket 恢復回應、健康檢查 timer 保留，新容器也建立 timer）、檢查 |

通過的 job 裡的映像：每個跑公開鎖定映像的容器，跑的都**正好是版本鎖的映像 ID**（逐一檢查）。第 1 輪的
結果檔把 n8n-webhook、n8n-worker 和 n8n-worker-runners 標成「built in this job or the package default」，其實
n8n-webhook 和 n8n-worker 跑的是鎖定的 n8n 映像 ID（`c8d7cd6bf08e`，為 n8n 容器用 digest 拉的），n8n-worker-runners
跑的是鎖定的 n8n-runners 映像 ID（`28c5a510d762`，為 n8n-runners 容器用 digest 拉的）；從 `666b035f6b23` 起，
`checks.py` 會把這種容器標成「lock digest」。
在本機建置的映像（litellm、hermes-agent、nextcloud-app、open-design*、headscale、headplane、
woow-cf-tunnel、9 個 MCP 管理器）都在 job 裡從鎖定的公開提交建置；這些建置不是逐位元組可重現的，
所以映像 ID 和參考機不同。

Runner 狀況（每個 job 都一樣）：Ubuntu 24.04.5 LTS、runner 映像 ubuntu-24.04 `20261129.29.1`（agent
`20261111.635`；第 1 到 6 輪全部 40 個 job 的標頭）、kernel 7.0（`7.0.0-1020-azure`，
或 GitHub 另一群 runner 上的 `7.0.0-1018-aws`）、Podman
`4.9.3+ds1-1ubuntu0.2`（= 版本鎖）、systemd 255、cgroup v2（systemd cgroup 管理）、netavark、
有 Quadlet、開啟 linger，安裝套件前沒有任何容器或 Quadlet 單元。

## 第 1 輪有四份公開日誌含拋棄式帳密

**發生什麼事。** 到 head `fea0b2c5630b` 為止，`collect.sh` 把每個多行的 podman secret 整個交給一個
`::add-mask::` 指令。GitHub 只會遮蔽這種值的第一行，其他行就以明文印出；而且因為值是按長度由長到短處理，
這些行在它們自己的單行遮蔽登記之前就印出來了。第 1 輪因此在四份公開 job 日誌裡留下產生的帳密：emqx-lock 和
emqx-main（MQTT 初始 CSV 裡含 MQTT 密碼的那一行）、odoo（渲染後的閘道設定和 odoo.conf 共 90 行，含
`db_password` 和 `admin_passwd`）、code-server（含密碼的設定）。用 `public-log-check.py` 檢查第 1 到 6 輪全部
30 個套件和實驗 job 的公開日誌，標出的正好是這四個（分別 1、1、90、2 行）；第 2 到 6 輪沒有多行的 secret。

**影響範圍。** 這些值是在那些 job 裡、在已經不存在的 GitHub runner 上產生的，對應的套件也只裝在那裡；完全不
涉及參考機或任何裝置。上傳的 artifact 是乾淨的（檔案清除有效；2027-01-03 到期）。第 52105140803 輪的日誌沒有
刪除：刪除會連帶移除本紀錄引用的 job 日誌，這個決定留給負責人。

**修正（head `666b035f6b23`）。** `credentials.py` 對每個值的每一行各登記一個 `::add-mask::`，再加上看起來像
帳密的 `key = value` 或 `key: value` 行的值，以及 CSV 裡像帳密的欄位的每個欄位值；多行合起來的值只用來清除日誌
檔。遮蔽登記完成之前，守門程式（`credentials.py guard`）只讓遮蔽指令和「masked N」那一行出現在主控台；其他任何
一行都會被扣下、讓這個步驟失敗，而且不印出、不保留任何日誌。`public-logs.sh` 是一輪結束後手動執行的工具（不會
自動執行），它讀取那一輪的公開 job 日誌，只要 collect 步驟開始到「masked N」之間顯示了任何內容就失敗（第 7 輪把它
當成這一輪裡的一個 job；那個 job 拿不到這一輪自己的 job 日誌，所以改成一輪結束後手動執行的工具）。單元測試：
`distribution/tests/test_fresh_install_credentials.py`。

**第 7 輪的檢查。** 自我測試七項檢查全部通過。EMQX、code-server、Odoo 三種形狀的多行 podman secret、一個 env 檔和 job 裡產生的五個值，共有 18 個必須遮蔽的字串；內層的 `collect.sh` 在「masked 21」那一行之前只印出 18 個單行遮蔽指令，沒有其他內容，也沒有缺少的遮蔽；印出 secret 的容器的日誌有收集並清除；收集到的 3 個檔案都不含 secret 的任何一行或值；守門程式擋下了舊遮蔽程式的輸出（反向對照）。公開日誌裡，這個 job 自己的 collect 步驟在日誌之前只顯示「masked 21 generated credential values (18 single-line masks)」，emqx-backport 只顯示「masked 6 generated credential values (5 single-line masks)」；這一輪結束後手動用 `public-logs.sh` 檢查這兩份 job 日誌：「masked N」之前沒有顯示任何內容。 Job：[experiment-mask](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52135114934/job/161213252402)。

**細修（head `fb7658db9be5`，2026-12-28）。** 檔案清除改成 `credentials.py scrub`，`collect.sh` 會檢查它的結束碼：日誌先移出artifact 目錄，只有清除結束碼為 0 才移回來；所以清除失敗，或這個步驟在清除完成之前就停了，都不印出任何日誌，也不留任何日誌給上傳步驟（結果檔保留）。網址裡的密碼不論在哪個鍵底下、甚至沒有鍵，都有自己的遮蔽（`db_uri = postgres://u:PW@db/x` 的鍵看起來不像帳密）：網址使用者資訊裡的密碼，以及看起來像帳密的查詢參數，原樣和百分比解碼後的兩種形式都遮。單元測試（值都是編的）用替身取代所有外部指令，直接跑 `collect.sh`：清除成功、清除失敗、清除途中步驟被停掉三種情況。

**第 8 輪的檢查。** 自我測試 11 項檢查全部通過。四個 podman secret（上面三種形狀，加上一個放在普通鍵 `db_uri` 底下的連線字串）、一個在普通鍵底下放資料庫網址的 env 檔和 job 裡產生的七個值，共有 21 個必須遮蔽的字串；內層的 `collect.sh` 在「masked 24」那一行之前只印出 21 個單行遮蔽指令，沒有其他內容，也沒有缺少的遮蔽；兩個網址密碼都有自己的遮蔽；收集到的 4 個檔案（其中一個套件日誌含有兩個網址密碼）都不含 secret 的任何一行或值。第二次內層執行的檔案清除會失敗：結束碼不是 0，除了遮蔽指令只印出一行，沒有印出任何日誌，它的 artifact 目錄裡也沒有留下任何檔案（那一行是什麼，自我測試到第 9 輪才檢查）。這個 job 自己的 collect 步驟在日誌之前只顯示「masked 24 generated credential values (21 single-line masks)」。保留的 artifact 裡，印出 secret 的容器那行網址是`connecting to postgresql://other:***@elsewhere:5432/app?sslmode=disable`；公開日誌裡是`connecting to ***elsewhere:5432/app?sslmode=disable`：公開日誌裡網址的 scheme 和使用者也被遮掉了（這是觀察到的結果，原因沒有確認）。這一輪結束後手動執行 `public-logs.sh 52149627094`：「masked 24」之前沒有顯示任何內容。Job：[experiment-mask](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52149627094/job/161257302140)。

**細修的修正輪（head `8b4ada82eb96`，2026-12-28）。** 非作者驗收發現：單行 JSON 裡的網址，查詢參數取出的值會帶著後面的 JSON 標點（`{"url":"https://h/x?token=T"}` 取出的是 `T"}`），所以值本身沒有自己的遮蔽，日誌裡的 `token=T` 這一行既不會被遮蔽，也不會被清掉。現在 `credentials.py` 讀每個網址時讀兩次：讀到引號或角括號為止，以及照網址語法能讀多遠就讀多遠（給本身含有這些字元的密碼用），兩種結果都保留；網址使用者資訊裡的密碼，也不會再被另一個 JSON 字串裡後面的 `@` 吞掉。驗收也發現三項「檔案清除失敗」的檢查，不論日誌是因為什麼原因被扣下都會通過；現在還要求出現守門程式的「masked N」那一行，以及 `collect.sh` 清除失敗時那句一字不差的訊息。單元測試用替身直接跑真正的 `collect.sh`，證明被守門程式擋下的執行、有 secret 讀不到的執行，都過不了這些檢查。

**第 9 輪的檢查。** 自我測試 13 項檢查全部通過。五個 podman secret（第 8 輪那四個，加上一個單行 JSON 的 secret，裡面網址的查詢參數有 `token`）、那個 env 檔和 job 裡產生的八個值，共有 23 個必須遮蔽的字串；內層的 `collect.sh` 在「masked 26」那一行之前只印出 23 個單行遮蔽指令，沒有其他內容，也沒有缺少的遮蔽；兩個網址密碼和那個 token 都有自己的遮蔽；收集到的 4 個檔案（套件日誌裡有兩個網址密碼，以及帶著 token 的 `token=`）都不含 secret 的任何一行或值。第二次內層執行的檔案清除會失敗：結束碼不是 0；除了遮蔽指令，它印出守門程式的「masked N」那一行，以及另外一行 `collect.sh: the file scrub did not exit 0: logs withheld (not printed, not kept)`，之後沒有印出任何日誌，它的 artifact 目錄裡也沒有留下任何檔案。這個 job 自己的 collect 步驟在日誌之前只顯示「masked 26 generated credential values (23 single-line masks)」；公開日誌裡，印出 secret 的容器那幾行是 `calling the hook with token=***`，以及和第 8 輪一樣的 `connecting to ***elsewhere:5432/app?sslmode=disable`。這一輪結束後手動執行 `public-logs.sh 52155067962`：「masked 26」之前沒有顯示任何內容。Job：[experiment-mask](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52155067962/job/161274779567)。

**網址取出的值不帶 JSON 標點（head `91981a4ca383`，2026-12-28）。** 從網址取出的值，有時還帶著 JSON 或 YAML 的標點：`{"url":"https://h/x?token=T","mode":"ro"}` 另外還取出 `T","mode":"ro`；YAML 的 `{url: https://h/x?token=T, mode: ro}` 也取出 `T,`；寫在 JSON 字串裡、引號用反斜線跳脫的網址（`{\"url\":\"https://h/x?token=T\"}`）只取出 `T\`，所以這時 `T` 本身沒有自己的遮蔽。現在 `credentials.py` 讓每個 JSON 或 YAML 字串在它的結尾引號處結束（引號連同跳脫它的反斜線，後面接逗號、右括號、冒號或行尾），取出的值去掉前面的引號和後面的標點、反斜線（原樣和百分比解碼後的兩種形式都是），並且把 JSON 字串的跳脫（`\"`、`\\`、`\/`、`\u0020` 到 `\u007e`）還原後再讀一次，最多三層。單元測試（值都是編的）逐一檢查每種形狀取出的確切值。自我測試多了第六個 secret：JSON 字串裡又放一段 JSON，裡面網址帶著另一個 token；印出 secret 的容器會單獨印出這個 token，套件日誌裡也有它。

**第 10 輪的檢查。** 自我測試 13 項檢查全部通過。六個 podman secret（第 9 輪那五個，加上「JSON 字串裡又放一段 JSON」的 secret）、那個 env 檔和 job 裡產生的九個值，共有 25 個必須遮蔽的字串；內層的 `collect.sh` 在「masked 28」那一行之前只印出 25 個單行遮蔽指令，沒有其他內容，也沒有缺少的遮蔽；兩個網址密碼和兩個 token 都有自己的遮蔽；收集到的 4 個檔案都不含 secret 的任何一行或值。第二次內層執行的檔案清除會失敗：結束碼不是 0；除了遮蔽指令，它印出守門程式的「masked N」那一行，以及 `collect.sh` 清除失敗的訊息這唯一的另一行，之後沒有印出任何日誌，它的 artifact 目錄裡也沒有留下任何檔案。這個 job 自己的 collect 步驟在日誌之前只顯示「masked 28 generated credential values (25 single-line masks)」；公開日誌裡，印出 secret 的容器那兩行是 `calling the hook with token=***` 和 `calling the escaped hook with token=***`。這一輪結束後手動執行 `public-logs.sh 52163283028`：「masked 28」之前沒有顯示任何內容。Job：[experiment-mask](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52163283028/job/161301066618)。

## 發現的套件缺陷

### 1. Woow_podman_omnigent_package `fa10bbb585e2`：第一次安裝可能在套用管理員設定時失敗

**發生什麼事。** 在全新主機上，`scripts/install.sh --yes` 建立並啟動所有單元，看到 `/health` 回 200
後，立刻執行一次 `scripts/admin-sync.sh`：在 `omnigent-server` 裡開一個新程序、對
`omnigent-postgres` 開一條新的資料庫連線。第 1、2 輪的 4 台全新 runner 中有 3 台在大約 22 秒後出現
`ERROR: the admin settings were not applied: could not apply the admin settings (OperationalError)`，
install.sh 在跑 smoke 檢查之前就以結束碼 1 停止（第 1 輪沒有任何探測；第 2 輪只有 `omnigent-server` 裡每秒一次的
監看程式）。第 4 輪的 4 台都沒有失敗；第 4 輪在 `omnigent-server` 和 `omnigent-runner` 裡每 0.5 秒解析一次名稱
（下面說明為什麼這兩個數字要分開看）。

**證據。**

- [第 1 輪 omnigent](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529187)：install 結束碼 1，訊息同上。
- 第 2 輪，3 台全新 runner：[omnigent-1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582494) 通過（admin-sync 在 runner 容器
  啟動後 2.4 秒執行：「'admin' already matches the settings」）；
  [omnigent-2](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582474) 和 [omnigent-3](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582557) 以同樣方式失敗。
- [第 4 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315)，另外 4 台全新 runner，在容器裡放了名稱解析探測：4 台全部通過（見下方「平台發現」）。
- 時間線，omnigent-2（UTC，取自步驟日誌、單元 journal 和監看程式）：13:17:21.3 install.sh 重啟
  所有單元；13:17:34.27 到 .33 建立並啟動 `omnigent-runner` 容器（在這之前 `UserNS=keep-id` 的
  映像複製要花約 10 秒）；13:17:34.36 `/health` 回 200，也就是 runner 加入網路後 30 毫秒；
  13:17:56.8 出現 OperationalError。omnigent-3：runner 在 13:18:25.515 啟動，13:18:25.538
  `/health` 回 200，13:18:48.1 出現 OperationalError。
- 監看程式（`omnigent-db-watch.py`：每秒一次，在 `omnigent-server` 裡解析 `omnigent-postgres`
  並開一條新的資料庫連線，連線逾時 5 秒）：兩個失敗的 job 裡，runner 啟動後的第一次探測都在 30 秒
  內沒有結束。omnigent-2：從 13:18:10 起每次探測都成功。omnigent-3：diagnose 步驟跑的同一種探測，大約在
  13:18:57（runner 啟動後約 31 秒）開始，13:19:17 結束時解析名稱得到 `gaierror: [Errno -3] Temporary failure
  in name resolution`（解析在 20 秒後放棄）；同一次探測的資料庫連線則成功。omnigent-1：從 runner 啟動後
  0.9 秒起每次探測都成功。
- PostgreSQL 沒有記錄這些嘗試的錯誤；它預設不記錄連線，所以這無法說明嘗試有沒有到達它。第 1 輪沒有
  監看程式，所以原因不是監看程式。
- 照文件再跑一次就會收斂：兩個失敗的 job 裡，`install-rerun`（僅供記錄）都通過（admin-sync
  「ok」，smoke 17 項通過、0 項失敗）。
- 平台：Podman `4.9.3+ds1-1ubuntu0.2`、netavark `1.4.0-4`、aardvark-dns `1.4.0-5`（Ubuntu 24.04
  套件，和參考機的版本相同）；網路 `omnigent` 開啟 DNS；只有一個 aardvark-dns 程序。

**原因。** 分兩部分。

- 推斷的觸發條件在平台（見下方「平台發現」）。失敗的那幾輪沒有記錄 MAC，所以這個判斷依據的是時間點、
  失敗的特徵、第 4 輪在 runner 加入時看到的 MAC 改變（那次沒有造成任何遺失），以及第 5、6 輪刻意改變 MAC 時
  的重現：`omnigent-runner` 最後加入 `omnigent` 網路。在 netavark 1.4.0 上，它的網卡可能變成網路 bridge 的 MAC 位址；
  `omnigent-server` 對閘道（aardvark-dns 回應名稱查詢的地方）的 ARP 項目仍記著舊的 MAC，於是它的名稱
  查詢都得不到回應，直到 ARP 項目更新為止：第 5、6 輪刻意改變 MAC 時是 15 到 32 秒（8 次改變 8 次都發生，
  錯誤同樣是 `Temporary failure in name resolution`）。
  伺服器既有的資料庫連線是容器直接連容器，不經過閘道，所以 `/health` 照樣回 200。
- 套件本身：`scripts/install.sh`（第 222 到 239 行）等到 `/health` 回 200 就執行一次 admin-sync；
  `scripts/admin-sync.py` 把任何例外都回報成「could not apply the admin settings (型別)」並以結束碼 1
  結束，沒有重試。runner 啟動大約 30 毫秒後 `/health` 才第一次回 200，所以如果 runner 加入時改變了
  bridge 的 MAC，這唯一的一次嘗試就會落在那段時間裡。套件的 CI 涵蓋從舊版安裝升級和 VM 冷開機，沒有涵蓋
  在全新主機上第一次安裝；它的舊版安裝測試夾具（`tests/rootless-legacy-fixtures.py`）在建立資料庫時，
  已經會對 SQLSTATE 為空、08001、08003 或 08006 的 OperationalError 重試。

**最小重現步驟。**

1. 一台全新的 GitHub 託管 `ubuntu-24.04` runner，裝好 rootless Podman 4.9.3、netavark、
   aardvark-dns 並開啟 linger（`distribution/ci/fresh-install/prepare-runner.sh`）。
2. `git clone https://github.com/WOOWTECH/Woow_podman_omnigent_package`，切到
   `fa10bbb585e2150f9758fd20a884e579e27df017`。
3. 執行 `scripts/install.sh --yes`：第 1、2 輪的 4 台中有 3 台以上面的訊息、結束碼 1 停止。再跑一次就以
   結束碼 0 結束（smoke 17 項全過）。

不含套件程式碼、刻意改變 bridge MAC 時的平台部分：在同一種 runner 上跑
`distribution/ci/fresh-install/bridge-mac-experiment.sh`（第 5、6 輪）：8 次改變每一次都讓執行中的容器
有 15 到 32 秒得不到名稱查詢的回應。

**建議修法（給套件負責人；這個 repo 沒有做任何修改）。** 在 admin-sync 裡，對暫時性的連線錯誤
（SQLSTATE 為空、08001、08003 或 08006 的 OperationalError，也就是套件測試夾具已經在重試的那組）
重試最多約 120 秒（遠超過 15 到 32 秒的那段時間）；或在 admin-sync 之前，先等到 `omnigent-server`
裡能解析 `omnigent-postgres` 並且連得上。

**對新裝置的影響。** 第一次安裝這樣失敗時，會在 smoke 檢查之前報錯停止，操作人員必須再跑一次 install.sh。
兩個數字分開看，因為條件不同：第 1、2 輪的第一次安裝 **4 次中 3 次**失敗（第 1 輪沒有探測，第 2 輪只有伺服器裡
每秒一次的監看程式），比較接近裝置上的安裝；第 4 輪 **4 次中 0 次**失敗，但那是診斷用的一輪，探測每 0.5 秒在 `omnigent-server` 和
`omnigent-runner` 裡解析名稱。這些探測流量本身可能縮短或避免中斷（第 4 輪 omnigent-4 裡，伺服器的 ARP 項目在
加入造成的 MAC 改變後約 0.24 秒就跟上），所以第 4 輪的條件可能和真實裝置不同。合起來算成 8 次中 3 次會低估
風險。這裡沒有測試既有機器的升級。

### 2. Woow_podman_hc_watchdog `f232c9fe6d15`：主機上沒有任何容器時安裝失敗

**發生什麼事。** `scripts/install.sh` 最後用 `podman-hc-watchdog --dry-run` 當 smoke 檢查。在
`podman ps -a` 列不出任何容器的主機上，`known_ids()`（`bin/podman-hc-watchdog` 第 243 行，每次執行
都由 `reconcile()` 呼叫）丟出「podman ps -a listed no container; not deciding what is an orphan」，
`main()` 回傳 1，install.sh 以 `install.sh: ERROR: podman-hc-watchdog --dry-run failed` 停止
（結束碼 1）。

**證據。** [第 1 輪 hc-watchdog](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529289)：在空的 runner 上 install 結束碼 1，出現
這兩行。[第 2 輪 hc-watchdog](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582466)：先單獨跑同一個指令（`empty-host-dry-run`，
僅供記錄）結束碼 1、訊息相同；啟動一個有健康檢查的容器（`workload-container`）之後，`install` 和
`heal-test` 都通過。

**最小重現步驟。** 在裝好 rootless Podman、沒有任何容器的全新主機上：clone
`https://github.com/WOOWTECH/Woow_podman_hc_watchdog`，切到
`f232c9fe6d15df524cf4c3e938f4fe393cb36f33`，執行 `python3 bin/podman-hc-watchdog --dry-run`：印出
上述錯誤、結束碼 1（`scripts/install.sh` 也一樣失敗）。

**建議修法（給套件負責人）。** 沒有任何健康檢查單元時，就不可能有孤兒：略過 `podman ps -a` 的查詢，
回報「沒有要檢查的」並以結束碼 0 結束；只有在有健康檢查單元、`podman ps -a` 卻什麼都列不出時才拒絕
判斷。

**影響。** 在任何應用程式容器出現之前安裝看門狗會失敗。從原始碼看（這裡沒有另外執行驗證）：在這種
主機上，timer（每 2 分鐘）和 path 單元每次執行也都會以結束碼 1 結束，直到出現容器為止。

## 平台發現：bridge 的 MAC 改變會讓名稱查詢中斷 15 到 32 秒；容器加入網路可能造成這種改變

這不是套件缺陷：來源是 Ubuntu 24.04 內附、參考機也在跑的 netavark `1.4.0-4`。推斷它是缺陷 1 的觸發
條件（推斷：失敗的那幾輪沒有記錄 MAC）。下面分三步列出證據（第 3 到 6 輪），最後說明它對 omnigent 以外的影響。

### 實驗：容器加入時的名稱解析（第 3 輪）

第 3 輪的 job [experiment-dns-join](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52116532646/job/161151371681)（`dns-join-experiment.sh`；用鎖定
digest 的公開映像，不含套件程式碼）：在新建、開啟 DNS 的 Podman 網路上，一個探測容器（omnigent-server
映像）每 0.5 秒解析一次另一個容器的名稱，每次解析各用一個執行緒；同時讓其他容器加入：先是 40 秒什麼都
不加入的對照階段，然後重複三次：加入一個用 `--userns keep-id:uid=1000,gid=1000` 啟動的容器（和
`omnigent-runner` 的啟動方式相同），再加入一個不用 keep-id 的容器，間隔 45 秒。

| 階段 | 解析次數 | 失敗 | 超過 2 秒 | 最久 |
| --- | --- | --- | --- | --- |
| 對照（沒有容器加入） | 80 | 0 | 0 | 0 毫秒 |
| 3 次 keep-id 容器加入 | 278 | 0 | 0 | 1 毫秒 |
| 3 次一般容器加入 | 271 | 0 | 0 | 0 毫秒 |

**結果：這一輪沒有卡住。** 光是有容器加入，不會讓查詢中斷。第 5、6 輪顯示，bridge 的 MAC 改變、探測容器
記著的 MAC 已經不屬於 bridge 時，查詢就會中斷；加入的容器會不會造成這種改變，取決於它網卡的隨機 MAC（這一輪
沒有記錄 bridge 的 MAC）。第 1、2 輪另外還看到兩件事：

- 兩種 GitHub runner 都發生過這個失敗：第 1 輪是 kernel `7.0.0-1020-azure`，第 2 輪兩次失敗都是
  `7.0.0-1018-aws`；第 2 輪通過的 job 在 `azure` 上。實驗是在 `azure` 上跑的。
- 在失敗的那段時間裡，剛加入的 `omnigent-runner` 用名稱連得到 `omnigent-server`（每 10 秒登入一次，
  都得到 HTTP 401 回應，直到 operator 帳號建立為止），而 `omnigent-server` 裡新開的程序卻解析不到
  `omnigent-postgres`。

### 在套件自己的容器裡探測（第 4 輪）

第 4 輪，<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315>：omnigent 再跑 4 台全新 runner（都在 `azure` 那一群），加上
`omnigent-dns-probe.py`：在 `omnigent-server` 和 `omnigent-runner` 裡，從各自容器啟動起的 180 秒內，
每 0.5 秒解析一次 `omnigent-postgres`（只查 IPv4，以及不限位址類型），每次解析後記下容器對預設閘道的
ARP 項目。4 次第一次安裝全部通過；每個容器每個 job 720 次解析，沒有一次失敗，最久 20 毫秒。在
[omnigent-4](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315/job/161157396188) 裡，`omnigent-server` 看到的閘道 MAC 就在 `omnigent-runner` 啟動的那一刻
改變了（UTC 13:54:31.5；runner 從一開始看到的就是新的 MAC），而伺服器的 ARP 項目在 runner 第一次看到新 MAC
後約 0.24 秒就跟上，所以那一次沒有任何查詢失敗：這幾輪觀察到的唯一一次加入造成的 MAC 改變沒有造成遺失。
omnigent-1 裡，伺服器的探測從加入前 10 秒就在跑，它看到的 MAC 沒有改變。omnigent-2 和 omnigent-3 裡，伺服器
第一次記錄的查詢分別在 runner 的探測開始後 78 毫秒和 60 毫秒，所以無法觀察加入時有沒有改變。

這個改變是 netavark 已知的行為，上游在 netavark 1.9.0 修掉了（commit `730e1bffb6e0`，「bridge: force
static mac on bridge interface」）：Linux 核心讓 bridge 使用它所有連接埠中最小的 MAC 位址，所以新加入的
容器可能改變 bridge 的 MAC；既有的 ARP 項目仍然記著舊的 MAC，送往舊 MAC 的封包都會遺失，直到 ARP 項目
更新為止（上游回報的情況大約 100 秒）。Ubuntu 24.04 內附的是 netavark `1.4.0-4`，也就是參考機在跑的
版本。加入的容器會不會改變 MAC，取決於它網卡的隨機 MAC，這和「有些全新安裝會失敗、有些不會」相符。

### 刻意改變 bridge 的 MAC（第 5、6 輪）

第 5 輪的 job [experiment-bridge-mac](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52120121946/job/161163070316)（`bridge-mac-experiment.sh`；用鎖定
digest 的公開映像，不含套件程式碼；`azure` runner）：同樣的探測容器，同時在 rootless 網路命名空間裡改變
bridge 的 MAC（`ip link set dev <bridge> address`）：兩次改成沒有任何連接埠使用的 MAC（`a1`、`a2`，每次都
等到探測容器的 ARP 項目顯示它），兩次再從它改掉（`b1`、`b2`）。bridge 的 `arp_notify` 是 0（MAC 改變時不
送 gratuitous ARP）；探測容器用的是核心預設的鄰居設定（基本可達時間 30 秒、5 秒後第一次探測、3 次單播
探測）。

| 改變 | 查詢開始卡住 | 改變後第一次得到回應 | 卡住的查詢（失敗） |
| --- | --- | --- | --- |
| 沒有改變（對照，30 秒） | 沒有卡住 | | 0（0） |
| 原本的 MAC 改成 `a1` | +0.3 秒 | +31.9 秒 | 63（33） |
| `a1` 改成 `b1` | +0.2 秒 | +23.7 秒 | 47（17） |
| `b1` 改成 `a2` | +0.2 秒 | +28.7 秒 | 57（27） |
| `a2` 改成 `b2` | +0.5 秒 | +23.0 秒 | 45（15） |

第 6 輪的 job [experiment-bridge-mac](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52122509044/job/161171174170)（同一個腳本，換一台全新 runner，`aws` 那一群；
`arp_notify` 和鄰居設定相同）：每次改變都再次讓查詢中斷；第一次得到回應分別在 +16.0 秒（`a1`）、+15.2 秒
（`b1`）、+16.7 秒（`a2`）和 +14.8 秒（`b2`）；有 4 次查詢以同樣的錯誤失敗，每次改變約 30 次查詢要等 5 到
15 秒才有回應。

**結果：bridge 的 MAC 每改變一次（兩台 runner 共 8 次中 8 次），執行中的容器就有 15 到 32 秒得不到名稱
查詢的回應。** 這段時間裡的查詢不是在 20 秒後以 `gaierror: [Errno -3] Temporary failure in name
resolution` 失敗（和 omnigent 失敗時的錯誤相同），就是要等 5 到 15 秒才有回應。探測容器對閘道的 ARP
項目，是在回應恢復時才換成新的 MAC。

### 對 omnigent 以外的影響（給負責人參考；這裡沒有做任何決定或修改）

- 這個 netavark 版本上每個開啟 DNS 的 Podman 網路都會受影響：只要有容器在網路上啟動（第一次安裝、更新，
  或 `Restart=always` 造成的重啟），它網卡的隨機 MAC 就可能變成 bridge 的 MAC，這時網路上其他容器可能得不到
  名稱查詢的回應，刻意改變時是 15 到 32 秒（第 5、6 輪）。啟動造成這種情況的頻率沒有量測：第 3 輪的六次加入
  沒有卡住，第 4 輪觀察到的那一次加入造成的改變也沒有造成遺失。照同樣的機制，其他送往閘道的流量（對外連線）
  應該也會遺失；這裡沒有測試。
- 像 omnigent 的 admin-sync 這種在容器啟動後立刻只試一次的步驟，落在這段時間裡就會失敗；重試時間比這段
  時間長的步驟則不會。通過的 16 個套件沒有檢查是否碰上過這段時間。
- 可能的方向（這裡都沒有測試）：換成含上游修正的 netavark（1.9.0 或更新；Ubuntu 24.04 的套件庫是
  1.4.0）、替每個 bridge 固定 MAC（上游修正的做法），或在套件裡對容器啟動後立刻執行的步驟加上重試。

## 沒有涵蓋的部分和原因

- **Woow_podman_woowtechbot**：只限內部（映像含 Google Antigravity 執行環境）；公開 CI 一律不建置、
  不拉取。
- **Woow_native_os_pi_agent**：原生安裝程式，不是 Podman 套件；它的鎖定版本包含 Antigravity CLI。
- **Woow_cockpit**（和它的容器 `woow-cockpit-pwa`、`apporo-cockpit-pwa`）：系統套件（apt 的
  Cockpit 和要 sudo 的附加元件），由映像建置那一線負責。EMQX 的 job 只用 `scripts/settings.py get`
  檢查設定引擎 2.0.8；要重播 Cockpit 設定頁需要 Cockpit 2026.12.27.1。
- **私有映像**：Home Assistant 的鎖定映像是從私有原始碼建置的；job 改跑它 FROM 的公開上游基底映像
  （Home Assistant Core 2026.9.1）當替代，所以 WOOWTECH 預裝層和 `homeassistant-mcp` 沒有涵蓋。
  Odoo 的鎖定映像來自私有的 PaaS 基底和私有 registry；job 跑套件自己預設的公開映像（官方
  Odoo 18.0-20260817、pgvector PostgreSQL 16）。
- **需要外部授權的部分**（帳號、權杖、硬體）：真正的 Cloudflare 通道（`apporo-cockpit-tunnel`、
  cf-tunnel 的權杖）、ngrok（`headscale-ngrok`、EMQX 的通道）、VPN 節點、Tailscale、模型供應商
  登入和 LLM 金鑰、SMTP 和公開網址、k8s 叢集憑證、Zigbee 和藍牙裝置。
- **升級和既有資料**：每個 job 都是在全新 runner 上第一次安裝；沒有測試從舊版套件升級，也沒有用參考機
  上的實際資料。
- **第一版映像實際出貨的 EMQX**：emqx-lock 只測了 `937ab4b` 本身。已決定的第一版映像會把上游 `a0f1eac` 的
  清理指令當作有記錄的回移加進去（這取代先前「一律不重新套用」的說法；那句話指的是參考機上手動加的版本，
  那個版本仍然一律不複製）。新項目 emqx-backport 涵蓋了這個組合，也就是第一版映像裡的 EMQX 單元，不包括映像的其他部分（第 7 輪，通過），包括有手動製造的殘留 entrance 容器時啟動 broker；沒有涵蓋：ngrok、真正的非正常關機，以及第一版映像建置時自己的修補步驟（那裡由建置套用回移；這裡由 `apply-backport.py` 把同一個記錄的指令套用到同一個 blob）。
- **MCP 管理器的簽章發佈路徑**：它們是用 `manage.sh install --skip-release-signature` 安裝的，這個檢查只比對
  映像標籤和乾淨的 checkout；簽章路徑（`--release-manifest` 和 `--source-checkout`）沒有跑過。
- **其他硬體**：runner 是 x86_64 虛擬機；ARM 裝置和實體周邊設備都沒有涵蓋。
- 本機建置映像的**逐位元組相同**（見上），以及參考機上的本機修改（一律不手動重新套用：它們不是被捨棄，
  就是上游已經修好；EMQX 的清理指令只以上面那個有記錄的上游回移進入第一版映像）。
- 每個套件的細節列在 [packages.json](../../ci/fresh-install/packages.json) 的 `not_covered`。
