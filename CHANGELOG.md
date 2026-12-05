# 修改紀錄

## 2026-12-06 電子紙：午夜後的溫溼度、USB 維護

- 午夜剛過時，今天的觀測還沒進資料庫（氣象署 00:00 的觀測 00:13 才寫入），室外顯示「今天沒有資料」，而且連未來 24 小時的預報範圍也不畫；
  Pico 下次 03:00 才更新，所以這個字會掛 3 小時。
  現在目前值改用最近的一筆（室外 3 小時內、室內 60 分鐘內，可以是昨天）；室外沒有觀測時仍顯示預報範圍；室內今天還沒有實測時範圍顯示「—」。
- 安裝 Pico 新版（依時段更新）時發現：lightsleep 中 USB 序列埠沒有回應，而且在 lightsleep 時接上電腦，Pico 會卡住不再下載（12/05 23:30 起，拔插後恢復）。
  `install-pico.ps1` 新增 `-LightSleep on|off|keep`；這次以 `off` 安裝（12/06 00:08，備份在 Windows 的 `pico-w-backup-20261206-000736`），00:11 下載成功。

## 2026-12-05 電子紙：依時段更新、樹莓派改用 git 部署

- 新設定 `update_hours`（樹莓派 `setting/AQDC-epaper.json`）：例如 `[0, 3, 6, 7, 8, 9, 12, 15, 18, 21]`，06～09 點每小時、其他時間每 3 小時，
  一天刷新 10 次（原本 48 次）。樹莓派在回應帶 `X-Next-Update`，Pico 照著在下一個整點下載，之後改時段不用重裝 Pico。
  不到 3 分鐘的整點會跳過，符合面板的最短刷新間隔。Pico 要裝新版才會照著做；舊版忽略這個標頭，維持每 30 分鐘。
- 樹莓派上的電子紙檔案原本是用 scp 放的，現在改成 git 管理：和 master 相同的檔案移到 `/home/pi/epaper-backup-20261205/before-git` 後快轉到 master。
  樹莓派沒有 GitHub 的 SSH 金鑰，`origin` 改成 HTTPS（公開 repo，只拉不推）。之後部署：`git pull` 後重啟服務。

## 2026-12-05 電子紙：室外預報範圍改為未來 24 小時

- 室外溫溼度下方的「預報」範圍，從「今天 0～23 時」改成「從現在起 24 小時內」的逐時預報最低～最高（含目前這個小時）。
  只用最新一份預報，不再用記憶體累積已經過去的小時，所以服務重啟後不會顯示「預報 —」。晚上看到的會是到明天同一時間的範圍。
  已部署到 rpi4-4g（舊檔備份在 `/home/pi/epaper-backup-20261205`），34 項電子紙測試通過。

## 2026-12-04 電子紙：Pico 新版安裝、溫度刻度

- 12/02 的省電與更新時間對齊已經用 USB 安裝到 Pico（舊檔備份在 Windows 的 `pico-w-backup-20261204-014340`）。重新開機後，01:47 第一次下載成功。
  還要確認：之後是否都在 :00、:30 下載；Wi-Fi 每次都能重新連上；省下多少電流。
- 溫度刻度的間隔原本只能是 5、10、20 度，4 格最少就是 20 度，所以 17～29 度會畫成 15～35 度，上方空一大段。
  現在也能用 2、3、4、6、8、15 度，選裝得下所有溫度的最小間隔，例如 17～29 度會畫成 16～32 度。
  已部署到 rpi4-4g（舊檔備份在 `/home/pi/epaper-backup-20261204`），34 項電子紙測試通過。

## 2026-12-02 電子紙：Pico W 省電

- Pico W 在家用 Wi-Fi 下載已經實測成功：從 12/02 00:12 開始，每 30 分 35 秒下載一次，到 09:23 共 19 次，全部 HTTP 200。
- 下載後用 `deinit()` 切斷無線晶片電源。原本的 `active(False)` 只停用網路介面，晶片仍有供電。
- 等待時改用 `machine.lightsleep`。它可能提早返回，所以依時間重複呼叫；幾乎立刻返回時，這一段改用一般等待，避免空轉。
  在 `epaper_config.json` 設 `wifi_power_off` 或 `light_sleep` 為 `false`，可以個別關閉。
- **還沒安裝到 Pico**。下次經 USB 安裝後，要確認：Wi-Fi 每次都能重新連上；USB 連著電腦時仍能用 Ctrl-C 中斷；省下多少電流（需要 USB 電流表）。
- 電池供電（3 顆 AA 鎳氫電池、TPL5110 定時斷電、量測剩餘電量）已有規劃，尚未實作。
- 室外溫溼度下方的範圍，從「今天實測的最低～最高」改成「今天預報的最低～最高」，畫成「預報 18~27　61~88」（「預報」只標一次）；室內仍是實測。
  資料用 3 天的逐時預報。氣象署約每 6 小時發布一次，新預報只從發布後開始，所以 `server.py` 會記住今天已經過去的小時；服務重啟後從當時的預報重新累積。
  已部署到 rpi4-4g（舊檔備份在 `/home/pi/epaper-backup-20261202`），33 項電子紙測試通過。
- 更新時間對齊：Pico 成功後在每小時的 0 分與 30 分下載（間隔維持 30 分鐘；時間取自樹莓派回應的 `Date` 標頭）。
  樹莓派改在 :08、:18 … :58 畫圖，Pico 下載時拿到 2 分鐘前畫好的圖。樹莓派端已部署；**Pico 端還沒安裝**，安裝前 Pico 仍以啟動時間起算每 30 分鐘下載。

## 2026-12-01 總結：Pico W 電子紙

在 Waveshare Pico-ePaper-5.65 顯示家裡的溫溼度、空氣品質、天氣預報、行程與待辦。
rpi4-4g 查資料並畫圖，Pico W 透過 Wi-Fi 下載後顯示；也可以從 Windows 經 USB 更新。細節見下面三節與 README「電子紙」。

| 項目 | 狀態 |
|---|---|
| Pi 端：查資料、畫圖、圖片服務（`AQDC_epaper`） | 已部署並實測 |
| 畫面：溫溼度線圖、雨量圖示、CO₂ / PM2.5、行程與待辦 | 已在實機顯示 |
| 行事曆（iCal） | 已設定並讀取成功 |
| Pico 端：Wi-Fi 下載、開機圖、問題畫面 | 已安裝；12/02 已在家用 Wi-Fi 下載成功 |
| 經 USB 更新、備份與安裝腳本 | 已實測 |
| Google Tasks | 程式已部署；待使用者登入授權 |
| 測試 | 97 項通過（Pi 上執行） |

**接下來：**
1. 在路由器確認有開 2.4 GHz，並把 `192.168.31.14` 固定給 rpi4-4g。
2. Pico W 在家接上電源，確認能透過 Wi-Fi 更新（約 4 分鐘後出現正常頁面）。
3. 完成 Google Tasks 授權（步驟見 README），再確認待辦有顯示。
4. 在家測試成功後，刪除 Windows 上不再需要的 Pico 備份（內含 Wi-Fi 密碼與下載金鑰）。

## 2026-12-01 電子紙：空氣品質與 Google Tasks

- 上方新增室內 CO₂、室內與室外 PM2.5；資料太舊時顯示「—」，偏高時用紅字，行事曆區的大小不變。
- 待辦可讀取 Google Tasks（唯讀），與待辦檔合併顯示。新增 `gtasks.py`、`gtasks_auth.py`、`setup-google-tasks.ps1`，沒有新增套件。設定步驟見 README「Google Tasks」。
- 已部署到 rpi4-4g，97 項測試通過。授權流程用假的用戶端資料測過 SSH 通道、state 檢查與取消授權；**還沒用真的 Google 帳號授權**（待使用者操作）。

## 2026-12-01 電子紙：Pico W 端

- 新增 `pico_epaper/pico/`（`main.py`、`epaper_client.py`、`epd5in65f.py`）、`install-pico.ps1`、`pico-serial.ps1`、`waiting_image.py`、`test/test_pico_client.py`。說明見 README「Pico W 端」。
- 已安裝到 Pico W。安裝前的檔案備份在 Windows 的 `~/pico-w-backup-20261201-before-wifi`（含 Wi-Fi 密碼）。
- 實機驗證（網路用模擬的）：SHA-256 錯誤時不刷新、正確的圖片會刷新並進入 sleep。實機驗證（真的連線）：開機立刻顯示開機圖，180 秒後嘗試連線；找不到 Wi-Fi（狀態 -2）時，把上方文字換成「找不到 Wi-Fi」並排定重試。**還沒在家裡實測 Wi-Fi 下載。**
- 開機圖與 12 種問題畫面合成 `screens.bin`（1 bit，約 110 KB），文字由 `waiting_image.py` 預先畫好，Pico 不需要中文字型。圖檔只放在本機與 Pico，不進版控。
- 曾出現 `connect` 回 `EPERM`，soft reset 後仍然發生，完整重開機後就沒再出現（最初的原因未查明）。因此 `EPERM` 連續 3 次會重開機，安裝後也改用完整重開機。
- v1.20.0 在還沒連上基地台時，`WLAN.active()` 會回傳 False，不能用來判斷 Wi-Fi 有沒有啟動。

## 2026-12-01 電子紙：Pi 端圖片服務

- 新增 `pico_epaper/`：`today.py`（查資料）、`agenda.py`（今天的行事曆與待辦）、`render.py`（Pillow 畫圖）、`server.py`（圖片服務），以及經 USB 手動更新的 `show-today.ps1` / `epd5in65f_stream.py`。說明見 README「電子紙」。
- 新增 `service/AQDC_epaper.service`、`setting_example/AQDC-epaper-default.json`、`test/test_epaper.py`；`requirements.txt` 加入 Pillow、icalendar、recurring-ical-events 與它們需要的套件。
- 溫度與溼度合併成一張圖（左右兩個刻度），空出的位置顯示今天的行程（iCal 私人網址）與待辦（`setting/epaper-todo.txt`）。`show-today.ps1` 改用主機畫好的圖，只保留一份畫圖程式。
- README「電子紙」加入微雪官網的電子紙與 Pico W 連結。
- Pico 驅動注意：MicroPython 的 `SPI(1)` 預設把 GP8（面板 DC）當 MISO，必須先建立 SPI 再設定 DC。
- rpi4-4g 部署：Pillow 與 iCal 相關套件裝進 `.venv`（原有套件未變動）；字型在 `pico_epaper/fonts/`；`setting/AQDC-epaper.json`（權限 600，token 隨機產生）；`AQDC_epaper` 已啟用，只綁 `192.168.31.14:8095`。已實測：正確 token 可下載且 SHA-256 一致，沒有或錯誤的 token 回 401，`127.0.0.1`、Tailscale 與無線 IP 都連不到。尚未用 Pico W 實際下載；行事曆已填入並讀取成功。
- 電子紙的檔案是用 scp 複製到 Pi，Pi 上的 git 還沒有追蹤它們。之後用 git 更新 Pi 前，要先移開 Pi 上同名的未追蹤檔案（`pico_epaper/` 的程式、service、設定範例、測試），否則 `git merge` 會拒絕覆蓋；`pico_epaper/fonts/` 與 `setting/` 要保留。

## 2026-11-20 除濕機自動開關排程、開 / 關機鍵與開關紀錄

- Portal 控制改為：`auto_enabled`（啟用自動開關）、排程 `auto_start_time`（預設 10:00）/ `auto_end_time`（預設 17:00）、以及一次性的開機鍵 / 關機鍵。自動開關只在「已啟用且位於排程內」作用，其餘時間不自動開也不自動關。（曾短暫以 `power` 做「保持關機」模式，已改成上述設計；`power=0` 仍是管理用的強制保持關機。）
- 新表 `actor_command`：Portal 每按一次鍵 INSERT 一列，actor 每個指令只送一次（成功才標記 `done`；失敗在 `COMMAND_TTL_SECONDS` 內重試，逾時 `expired`；多筆等待只執行最新）。邏輯 `actor_logic.plan_commands`。按鍵不會停用自動開關。
- 新表 `actor_switch_log`：機器開關狀態每次改變（含手動、按鍵、啟動）記一列（時間、開/關、原因、當時濕度）；Grafana「AQDC dashboard」據此顯示 annotation 與狀態時間軸。
- **需先對資料庫執行 README 該節的 ALTER TABLE / CREATE TABLE，再部署新版 `actor.py`**。
- rpi4-4g 部署：`actor_RD-200HH1_botton` 的 `auto_enabled`=1、`auto_start_time`=10:00、`auto_end_time`=17:00；已建立 `actor_switch_log`、`actor_command`；已對 Grafana「AQDC dashboard」套用 `grafana/add_dehumidifier_switch.py`（grafana.db 修改前備份：`/home/pi/grafana.db.bak-20261120-switch`）。actor 因日立雲端登入失敗，按鍵指令、開關紀錄尚未在實機上對真實設備觸發過（以替身測試過資料庫流程）。

## 2026-11-20 readSensor 的 Prometheus 指標

- 新增 `sensor_metrics.py`：`readSensor.py` 在 `parse_payload` 之後、寫入 MySQL 之前更新指標，並在 `/metrics` 提供，讓 Portal 的 Prometheus 直接抓讀數。資料庫寫入失敗時指標仍會更新；MySQL 寫入、資料表、交易處理未更動。
- 指標：`aqdc_temperature_celsius{sensor}`、`aqdc_humidity_percent{sensor="dht22"}`、`aqdc_co2_ppm{sensor="mhz19b"}`、`aqdc_pm_ug_per_m3{size}`、`aqdc_last_reading_timestamp_seconds{sensor}`（細節見 README「Prometheus 指標」）。
- HTTP 用標準函式庫 `http.server`，不用 `prometheus_client`：只有 5 組 gauge，不增加相依套件，也免去固定版本與發佈日查證。
- 位址：預設 `127.0.0.1:9106`；`AQDC-home.json` 的 `metrics.host/port` 或環境變數 `AQDC_METRICS_HOST/PORT` 可改。拒絕綁 `0.0.0.0`；綁定失敗每 30 秒重試，不影響主迴圈。
- `service/AQDC_local.service` 加 `After=tailscaled.service` 與 `Wants=tailscaled.service`。
- 新增 `test/test_metrics.py`。
- rpi4-4g 部署：`setting/AQDC-home.json` 加 `"metrics": {"host": "100.122.167.97", "port": 9106}`（Tailscale IP，不綁 0.0.0.0 也不綁 127.0.0.1）；新 service 檔已安裝並重啟 `AQDC_local`。`curl http://100.122.167.97:9106/metrics` 的數值與四張表最新一筆一致。

## 2026-11-20 穩定性與正確性修正

依程式審查的建議逐項修正。**未在實機上執行**：開發環境沒有 Python / Arduino / 感測器，
只有純邏輯部分寫了單元測試（`test/test_logic.py`），部署後請依 README 的「驗證」一節確認。

### 新增檔案
| 檔案 | 用途 |
|---|---|
| `common.py` | 共用的設定載入、資料庫連線（含逾時）、log 密鑰遮蔽，取代各程式重複的程式碼 |
| `sensor_parse.py` | 解析 Arduino JSON 並檢查數值範圍（純函式） |
| `actor_logic.py` | 除濕機的時段比對、狀態挑選、在家判斷（純函式） |
| `healthcheck.py`、`service/AQDC_health.*` | 資料新鮮度檢查，過期則記錄並可選擇 webhook 通知 |
| `test/test_logic.py` | 上述純邏輯的單元測試 |
| `CHANGELOG.md`、`MIGRATION.md` | 本紀錄、舊版升級說明 |

### Bug 修正
| 檔案 | 問題 → 修正 |
|---|---|
| `readElectricity.py` | 時間用 `gmtime`（UTC），其他程式用本地時間 → 改為本地時間（**舊資料需遷移**，見 MIGRATION.md） |
| `readWeb.py` | 從 `urllib.error` 匯入 `HTTPError`，抓不到 `requests` 的例外 → 改用 `requests` 的例外，並改為 `raise_for_status()` 後統一處理 |
| `readWeb.py` | `requests.get` 沒有 timeout，對方不回應會永久卡住 → 加 15 秒 timeout |
| `readWeb.py` | `except` 內引用可能未定義的 `cwa_dict`（`NameError`）→ 重寫流程，不再有此狀況 |
| `readWeb.py` | `async` 內呼叫同步 `requests` / `time.sleep`，沒有實際非同步效果 → 改為普通同步迴圈 |
| `readWeb.py` | SQL 以字串拼接，欄位名與值來自外部資料 → 參數化查詢 + 欄位白名單 |
| `readWeb.py` | 例外訊息會把含 API key 的 URL 寫進 log → 以 `redact()` 遮蔽；移除每次輪詢的 `print(json.dumps(data))` |
| `readWeb.py` | EPA 回傳空陣列時 `item` 未定義 → 檢查後回傳 None |
| `readWeb.py` | CWA / EPA 任一失敗會連帶影響另一邊 → 兩個來源各自處理；成功後 10 分鐘、失敗後 1 分鐘重試 |
| `readElectricity.py` | 設定檔路徑 `AQDC-home.json` 與其他程式的 `./setting/` 不一致 → 統一走 `common.py` |
| `readElectricity.py` | 辨識失敗 / 二次確認時沒有 `sleep`，會空轉狂拍照 → 等待 30 秒 |
| `readElectricity.py` | `except` 內 `print(sql)` 時 `sql` 可能未定義；`finally` 內 `camera` 可能未定義 → 修正 |
| `readElectricity.py` | SQL 字串拼接 → 參數化；`DEBUG` 預設改為關閉（`AQDC_DEBUG=1` 開啟） |
| `Arduino/readData_JSON` | `dht_t==NAN` 永遠為 false → 改 `isnan()`，且最多重試 5 次，不再可能無限迴圈 |

### 感測器資料（Sensor）
- **讀取失敗不再送舊值**：PMS7003 讀不到時改送 `null`（原本沿用上一次的值）；MH-Z19B 回 0、DS18B20 回 -127 也送 `null`。
- **數值範圍檢查**（`sensor_parse.py`）：CO2 300–5000、濕度 0–100、溫度 -40–85 等，超出範圍的感測器整組不寫入並記錄 warning。
- **序列埠**：`readline` 加 timeout；積壓多行時只取最新一行（原本會把舊資料全部標上現在時間）；`SerialException`（USB 掉線）自動重連；資料庫錯誤自動重試。
- **四張表寫入同一個交易**，失敗整批 rollback。

### 除濕機控制（`actor.py`）
- **主迴圈錯誤處理**：API / 資料庫例外只記錄並進入下一輪，不再讓程式崩潰；連續失敗 3 次後自動重新登入。啟動時登入失敗也會重試。
- **資料新鮮度**：CO2、濕度資料超過 15 分鐘沒更新視為失效。CO2 失效時維持原在家狀態；濕度失效時不做自動開/關機。
- **在家判斷**（`PresenceDetector`）：取近 10 分鐘平均；平均 > 600 ppm 判定在家，平均 < 500 ppm 且持續 30 分鐘才判定外出，500–600 之間維持原狀態。（原本單點 > 600 即在家）
- **時段比對**：區間改為「起點含、終點不含」（原本整點那一分鐘會漏掉）；支援跨午夜（`start_time > end_time`）。
- **預設狀態明確化**：都不符合時使用 `state` 編號最小的一筆（行為與舊版相同，但不再依賴迴圈變數殘留）；表為空時記錄錯誤並略過該輪。
- **設定套用**：狀態改變，或同一狀態的 `humid_setting` / `set_fan_speed` 被改過時就套用（原本只有狀態改變時才套用）；套用失敗不更新狀態，下一輪重試。
- **重複指令**：同一道指令 3 分鐘內不重送，避免雲端狀態延遲造成重複下指令。
- **壓縮機保護**：濕度自動開/關機之間至少間隔 10 分鐘（電源按鈕強制關機與 `auto_turn_off=0` 開機不受限）。
- **其他**：每輪只開一個資料庫連線；改用 loguru 寫 `./log/actor.log`；修正「高於上限」訊息誤印下限值；移除 `print` 內寫死的 `600`。
- 上述門檻都可在 `AQDC-actor.json` 內選填覆蓋（見 README）。

### 部署
- 所有 service 加上 `RestartSec=10`，避免異常時快速重啟迴圈。
- `.gitignore` 加入 `log/`。
- `setting_example/AQDC-home-default.json` 加入選填的 `healthcheck`。

### 未處理（刻意保留）
- `Arduino`：`pms.passiveMode()` 仍為註解、`autoCalibration()` 仍為開啟、`delay(60000)` 與 SoftwareSerial 輪流 `listen()` 的架構未動——這些會改變硬體行為，需要實機驗證，建議另外測試。
- `readElectricity.py`：七段顯示器 OCR 的裁切座標與閾值仍為寫死；建議長期改用智慧插座 / PZEM-004T 這類可直接回報電壓電流的設備。
- `api/app/main.py`（冰箱 AM2108 API）未審查也未修改；已知會 `print` 含密碼的資料庫連線字串、並以 `debug=True` 啟動。
- 服務間仍以資料庫輪詢溝通（未導入 MQTT / Home Assistant）。

## 2026-11-20（續）Pi 實機部署時發現的問題

- **資料表名稱可設定**：`AQDC-home.json` 新增選填 `table_names`，例如 `{"cwa_Home": "cwa_home", "epa_Home": "epa_home"}`。
  Linux 的 MariaDB 預設區分大小寫（`lower_case_table_names=0`），部署的 Pi 上實際表名是小寫；沒設定則沿用 `cwa_Home` / `epa_Home`。`readWeb.py`、`healthcheck.py` 已套用。
- **EPA 解析修正**：目前使用的端點 `aqx_p_212` 直接回傳 list，而不是 `{"records": [...]}`，舊版會每分鐘丟出 `TypeError`（log 因此膨脹到數百 MB）。
  解析移到 `web_parse.py`，同時支援 list 與 dict，並取最新 `monitordate` 時間點的 PM2.5 / PM10；空值、空字串會略過。
- **CWA 缺測值**：溫度、濕度小於等於 -90（官方以 -99 等代碼表示無資料）整筆捨棄；氣壓缺值只是不存該欄位。
  CWA 的 URL、參數（`Authorization`、`StationId`）與回傳結構（`records.Station[].WeatherElement`）經實機驗證**沒有變動**，沒有查到官方的異動公告，也沒能讀取官方產品說明文件的缺測代碼章節。
- `setting_example` 的 EPA 範例改為 `aqx_p_212` 並加上 `filters=siteid,EQ,24`（固定新竹測站），避免依賴回傳順序。
- `test/test_logic.py` 加入 CWA / EPA 解析測試。
- `actor.py`：登入失敗的重試間隔改為指數退避（60 秒起、最長 15 分鐘）。

### 2026-11-20 rpi4-4g 部署紀錄
- 備份：Pi 上原本未提交的修改已存成分支 `pi-local-changes-20261120`（含小寫表名、`checkAlwaysOff` 的除錯 `print`），再以 `master` 覆蓋。
- `setting/AQDC-home.json`：`host` 由 `192.168.31.15`（無線網卡 IP，Pi 改用有線後連不到）改為 `127.0.0.1`，並加入 `table_names`（小寫）。舊檔備份為 `AQDC-home.json.bak-20261120`。
- 已啟用：`AQDC_cwa`（恢復寫入）、`AQDC_local`（恢復寫入）、`AQDC_health.timer`；`AQDC_actor` 因日立雲端登入失敗無法工作（見下）。
- `AQDC_electricity` 未架設硬體，未安裝；`home_electricity` 資料表不存在，所以不需要時區遷移。
- `actor` 失敗原因：`LibJciHitachi` 登入時 `RuntimeError: An event occurred but wasn't accompanied with data when refreshing RD-200HH1 support code`。
  升級到最新版 1.7.2 結果相同，不是版本問題；通常代表日立雲端沒有回傳設備的 support code（設備離線 / 未連上雲端，或官方 App 正在使用）。

### 2026-11-20 氣象署測站改為「家」與「工作地點」
- 設定檔 `cwa.stations` 可列出多個測站（`id`、`label`、`table`），每個測站各抓各的、各寫各的表；沒有 `stations` 時沿用舊的 `cwa.params.StationId`（寫入 `cwa_Home`）。
- 因為 `cwa_home` 的主鍵只有 `DateTime`，同一觀測時間的兩個測站會互相衝突，所以工作地點寫入結構相同的新表 `cwa_work`（`CREATE TABLE cwa_work LIKE cwa_home`）。
- 資料集改用 `O-A0001-001`（自動氣象站，876 站）：`O-A0003-001` 裡的自動站氣壓是 -99，這個資料集才有氣壓。
- 測站（距離以 WGS84 座標計算）：
  - 家（新竹市東區柴橋路）：**國三S103K**（`CAD090`，新竹市東區），距柴橋路約 0.3～1.3 公里。
  - 工作（國立清華大學）：**新竹市東區**（`C0D660`），距清大約 0.95 公里。
- 回傳的測站代碼必須與請求相符才寫入（`parse_cwa(station_id=...)`）；`healthcheck.py` 會檢查每個測站的表。
- 注意：`cwa_home` 既有歷史資料是「新竹」（`467571`，竹北市局屬站），切換後同一張表會混有兩個測站，以 `StationName` 區分；Grafana 面板若不分測站，會在切換時間點出現落差。

### 2026-11-20 除濕機改為「不在家才運作」，每半小時判定
- `actor.py` 新增選填設定（`AQDC-actor.json`）：
  - `AWAY_ONLY`（預設 false）：true 時在家一律關機，不在家才依濕度控制。
  - `CONTROL_INTERVAL_MINUTES`（預設 0 = 每分鐘）：開關判定間隔，以當天 0 點起算對齊（30 即整點與 30 分各一次）。判定失敗（例如雲端指令失敗）不消耗該時段，下一輪重試。
- 開關條件改為：濕度 **> `humid_upper_limit`** 開機；濕度 **<= `humid_lower_limit`** 關機（原本是 `>=` 與 `<`）。邏輯拆成 `actor_logic.decide_switch`，附單元測試。
- `power=0`（電源按鈕強制關機）仍每分鐘檢查，不受判定間隔限制。
- rpi4-4g 的設定：`AQDC-actor.json` 加入 `AWAY_ONLY: true`、`CONTROL_INTERVAL_MINUTES: 30`；資料庫 `actor_RD-200HH1_botton` 設為 `power=1, auto_turn_off=1`；`actor_RD-200HH1` 中 `in_home=0` 的狀態改為 `humid_setting=50, humid_lower_limit=50, humid_upper_limit=60`（修改前的值記錄在下方部署紀錄）。
  修改前（可用來還原）：`actor_RD-200HH1_botton`：`power=0, auto_turn_off=0`；`actor_RD-200HH1`（state, in_home, humid_setting, lower, upper, fan）：`(0,0,55,60,65,2)`、`(2,0,40,45,55,4)`，其餘 `in_home=1` 的列未改動。`AQDC-actor.json` 備份：`AQDC-actor.json.bak-20261120`。
- 已刪除 rpi4-4g 上 10 個已輪替的 `log/readWeb.20*.log`（約 2.5GB，內容幾乎都是資料庫連不上的錯誤）；使用中的 `readWeb.log` 保留。

### 2026-11-20 Grafana 與 API
- 新增儀表板「AQDC 工作地點」（`grafana/dashboards/aqdc-work.json`，uid `aqdc-work`）：工作地點測站、目前溫度 / 濕度 / 氣壓，以及工作地點與家（國三S103K）的溫度、濕度、氣壓對照曲線，和最近 10 筆觀測。以 provisioning 方式載入（`grafana/provisioning/aqdc.yaml`，複製到 `/etc/grafana/provisioning/dashboards/`）。
- rpi4-4g：Grafana 的 MySQL 資料來源位址由 `192.168.31.15:3306` 改為 `127.0.0.1:3306`（有線 / 無線切換不再影響儀表板）。
- `api/app/main.py`：移除啟動時 `print` 含密碼的資料庫連線字串。
- 日立雲端登入問題（設備需重新設定連網功能）：待使用者回家處理，`actor` 先維持重試。
- 部署踩到的坑：provisioning 路徑指向 `/home/pi/...` 時，Grafana 因 systemd 沙箱無法讀取（`lstat /home/pi: permission denied`），服務會反覆重啟；改成把儀表板 JSON 複製到 `/var/lib/grafana/dashboards/aqdc/`（與 portal 相同做法）。部署程序已更新到 README。
- Grafana 資料庫修改前備份：`/home/pi/grafana.db.bak-20261120-datasource`。

### 2026-11-20 資料清理與待辦
- 依要求刪除 `cwa_home`（2 筆，新竹站）與 `cwa_work`（1 筆）1 天內的資料；備份在 rpi4-4g 的 `/home/pi/cwa_deleted_20261120.json`。刪除後 17:00 的時間戳空出，`AQDC_cwa` 下一輪會寫入國三S103K / 新竹市東區的觀測。
- **待辦**：
  - 日立雲端登入失敗（`support code` 沒回應）：回家後在設備上重新設定連網功能，並確認官方 App 沒有同時開啟；恢復後 `actor` 會依新規則（不在家、濕度 >60 開、≤50 關、每 30 分鐘判定）自動運作，請觀察 `log/actor.log`。
  - `aqdc-api` 仍以 `debug=True` 對 `0.0.0.0` 開放；MariaDB 的 `AQDC@'%'` 未限縮來源。
  - Grafana 警報 email 的 SMTP 密碼失效（Gmail 535）。
  - （2026-12-01 新增，待定）電子紙自動更新：Pico W 放在家裡，透過 Wi-Fi 向 rpi4-4g 下載圖片。**Pi 端與 Pico 端都已完成並安裝**（見 2026-12-01），只差在家裡實測。回家後要確認：
    - 修好 Pico W 的 Wi-Fi：2026-12-01 實測 Pico 的 Wi-Fi 正常（掃到 16 個 2.4 GHz 基地台），但掃不到 `main.py` 設定的家用 Wi-Fi。測試時不在家，這是預期結果；rpi4-4g 在家掃描兩次也只看到 `Trent_WAP_5G`（結果可能不完整），需到路由器確認有開 2.4 GHz（Pico W 不支援 5 GHz），並把 `192.168.31.14` 固定給 rpi4-4g。
    - Pico 不在家時，無法直接連到 rpi4-4g（Tailscale / 家用區網），需要有驗證的 HTTPS 下載網址，或由電腦經 USB 更新。
    - 目前用 `install-pico.ps1 -Ssid` 經 USB 設定 Wi-Fi。不接電腦的設定方式（未決定）：藍牙（BLE）或 Pico 自己開熱點的設定網頁。目前的 MicroPython v1.20.0 沒有 `bluetooth` 模組，用 BLE 需先備份並更新韌體；傳送密碼必須加密，且只在設定模式開放。
    - 兩次刷新至少間隔 180 秒、至少每 24 小時刷新一次，刷新後讓面板進入 sleep。
  - Wi-Fi：`Trent_WAP_5G` 已連線；兩個網路設定檔（`Trent_WAP_5G`、`Wired connection 1`）的 `connection.autoconnect-retries` 已設為 0（無限重試），斷電重啟後會持續嘗試連線。
  - Pi 上的備份檔（`setting/*.bak-20261120`、`api/.env.bak-20261120`、`preconfigured.nmconnection.bak`、Grafana 資料庫備份）已刪除；仍保留 `/home/pi/cwa_deleted_20261120.json`（被刪的氣象署資料）與 `/home/pi/crontab.bak-20261120`。
