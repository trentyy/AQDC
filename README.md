# AQDC — Air Quality Data Collector

收集室內空氣品質（CO2、PM、溫濕度、用電）與戶外氣象 / 空品資料存入 MySQL，
並依在家狀態與濕度自動控制日立除濕機（RD-200HH1）。資料可用 Grafana 顯示。

> 從舊版升級請看 [MIGRATION.md](MIGRATION.md)；修改內容見 [CHANGELOG.md](CHANGELOG.md)。

## 架構

```
Arduino ──USB 序列埠 JSON──▶ readSensor.py ──┐
Pi Camera ─(七段顯示器 OCR)─▶ readElectricity.py ─┤
氣象署 / 環境部 API ────────▶ readWeb.py ─────┼──▶ MySQL ◀── Grafana
                                              │      ▲
                       actor.py ◀─────────────┘      │ 讀 CO2 / 濕度 / 狀態設定
                          └──▶ 日立雲端 API ──▶ 除濕機   healthcheck.py（檢查資料是否過期）
```

| 程式 | 作用 | systemd |
|---|---|---|
| `readSensor.py` | 讀 Arduino（DS18B20、DHT22、PMS7003、MH-Z19B）寫入資料庫 | `AQDC_local` |
| `readWeb.py` | 每 10 分鐘抓氣象署 / 環境部資料 | `AQDC_cwa` |
| `readElectricity.py` | 拍照讀延長線電錶的電壓電流（需要 Pi Camera） | `AQDC_electricity` |
| `actor.py` | 控制除濕機 | `AQDC_actor` |
| `healthcheck.py` | 檢查各表是否太久沒有新資料 | `AQDC_health.timer` |
| `pico_epaper/server.py` | 畫電子紙圖片，供 Pico W 在區網下載（見「電子紙」） | `AQDC_epaper` |
| `api/` | 冰箱溫濕度（AM2108）的收資料 API，Docker 部署 | docker compose |

共用程式：`common.py`（設定 / 資料庫）、`sensor_parse.py`（資料檢查）、`actor_logic.py`（控制邏輯）。

## 硬體

- Raspberry Pi（伺服器、資料收集、跑所有 Python 服務）
- Arduino Uno + 感測器：DS18B20（溫度）、DHT22（溫濕度）、PMS7003（PM1 / PM2.5 / PM10）、MH-Z19B（CO2）、I2C LCD 2004
- Raspberry Pi Camera（拍延長線的電錶）
- 日立除濕機 RD-200HH1（透過 LibJciHitachi 雲端 API 控制）

## 部署（Raspberry Pi）

### 1. 系統設定

```bash
sudo timedatectl set-timezone Asia/Taipei   # 所有時間戳記都用本地時間，務必設定
sudo apt install -y python3-venv git mariadb-client   # MySQL 可在同機或其他主機
```

### 2. 取得程式與安裝套件

```bash
cd /home/pi/Github
git clone git@github.com:trentyy/AQDC.git && cd AQDC
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

`readElectricity.py` 使用系統 Python（需要 `picamera`、`RPi.GPIO`、opencv、pytesseract 等），
另外在系統安裝：`sudo apt install python3-picamera python3-opencv python3-numpy python3-pil python3-matplotlib tesseract-ocr python3-pymysql python3-loguru`
（`picamera` 只支援 Raspberry Pi OS Buster 及更早版本；較新的系統建議改用智慧插座取代這個程式）。

### 3. 設定檔

```bash
mkdir -p setting log pic
cp setting_example/AQDC-home-default.json  setting/AQDC-home.json
cp setting_example/AQDC-actor-default.json setting/AQDC-actor.json
```

編輯這兩個檔案（已被 `.gitignore` 排除，不會進版控；建議 `chmod 600 setting/*`）。
設定目錄預設 `./setting`，可用環境變數 `AQDC_SETTING_DIR` 改位置。

**`AQDC-home.json`**：`host/user/pw/db` 是 MySQL；`cwa` 是[氣象署開放資料](https://opendata.cwa.gov.tw/)（`Authorization` 為你的授權碼、`StationId` 為測站）；
`airtw_epa` 是[環境部開放資料](https://data.moenv.gov.tw/)；`healthcheck.notify_url` 選填，填 webhook 網址就會在資料過期時通知。
`healthcheck.max_age_minutes` 可選填，例如 `{"home_dht22": 5}` 覆蓋各表的容許延遲（分鐘）。
`table_names` 可選填，對應資料表的實際名稱，例如 `{"cwa_Home": "cwa_home", "epa_Home": "epa_home"}`（Linux 的 MySQL 區分大小寫）。

**資料庫位址（`host`）**：資料庫與服務在同一台 Pi 時，請填 `127.0.0.1`，不要填網卡 IP。
同一台 Pi 有線（eth0）與無線（wlan0）的 IP 不同（本專案為 192.168.31.14 / .15），填其中一個會在切換網路後連不到資料庫；
`127.0.0.1` 與網路介面無關。Docker 容器內的服務（`api/`）則填 Docker 閘道位址（見 `docker-compose.yml` 的 `host.docker.internal`）。
從其他電腦連線（Grafana、DB 工具）請用 Tailscale 位址或主機名稱，這類位址也不會隨有線 / 無線切換而變。

**`AQDC-actor.json`**：`EMAIL`、`PASSWORD`、`DEVICENAME` 為日立 App 帳號與設備名稱。以下為**選填**，沒寫就用預設值：

| 鍵 | 預設 | 說明 |
|---|---|---|
| `CO2_HOME_PPM` | 600 | 近期平均 CO2 高於此值 → 在家 |
| `CO2_AWAY_PPM` | 500 | 平均低於此值且持續 `AWAY_MINUTES` → 外出（介於兩者之間維持原狀態） |
| `AWAY_MINUTES` | 30 | 外出判定的持續時間 |
| `CO2_WINDOW_MINUTES` | 10 | CO2 取平均的時間範圍 |
| `SENSOR_STALE_MINUTES` | 15 | 感測器資料超過幾分鐘沒更新就視為失效 |
| `MIN_SWITCH_SECONDS` | 600 | 濕度自動開 / 關機的最短間隔（保護壓縮機） |
| `COMMAND_COOLDOWN_SECONDS` | 180 | 同一道指令的重送間隔 |

### 4. 資料庫

程式用到的資料表（欄位名稱需一致；`fridge_AM2108` 由 `api/` 自動建立）：

| 資料表 | 欄位 |
|---|---|
| `home_ds18b20` | `time`, `temperature` |
| `home_dht22` | `time`, `temperature`, `humidity` |
| `home_pms7003` | `time`, `pm1`, `pm2_5`, `pm10` |
| `home_mhz19b` | `time`, `temperature`, `co2` |
| `home_electricity` | `time`, `Voltage`, `Ampere` |
| `cwa_Home` | `StationName`, `DateTime`, `AirTemperature`, `RelativeHumidity`, `AirPressure` |
| `epa_Home` | `PM2_5`, `PM10`, `time` |
| `actor_RD-200HH1` | `state`, `in_home`, `start_time`, `end_time`, `humid_setting`, `humid_lower_limit`, `humid_upper_limit`, `set_fan_speed`, `description` |
| `actor_RD-200HH1_botton` | `power`, `auto_turn_off`, `auto_enabled`, `auto_start_time`, `auto_end_time`（單列，見「除濕機：自動開關排程與開 / 關機鍵」） |

`actor_RD-200HH1` 每列是一個狀態：在 `[start_time, end_time)` 且 `in_home` 相符時套用該列的風速與濕度設定；
`start_time > end_time` 代表跨午夜；都不符合時用 `state` 編號最小的一列。
`cwa_Home`、`epa_Home` 的時間欄位建議設為主鍵 / 唯一鍵，程式用 `INSERT IGNORE` 避免重複。

### 5. Arduino

用 Arduino IDE 安裝函式庫 ArduinoJson（v6）、DallasTemperature、OneWire、DHT、PMS、MHZ19、LiquidCrystal_I2C，
燒錄 `Arduino/readData_JSON/readData_JSON.ino`，以 USB 接到 Pi（預期為 `/dev/ttyACM0`，不同請改 `readSensor.py` 的 `COM_PORT`）。
感測器讀不到時韌體會送 `null`，不會送舊值或錯誤值。

### 6. 啟動服務

```bash
sudo cp service/AQDC_*.service service/AQDC_*.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now AQDC_local AQDC_cwa AQDC_actor AQDC_health.timer
sudo systemctl enable --now AQDC_electricity   # 有接 Pi Camera 才啟動
```

service 內的路徑預設為 `/home/pi/Github/AQDC` 與使用者 `pi`，不同請自行修改。

### 7. 冰箱 API（選用）

```bash
cd api && printf 'DBHOST=...\nUSER=...\nPW=...\nDB=...\n' > .env   # 變數名稱見 api/app/main.py
cd .. && docker compose up -d --build
```

## 驗證

```bash
python3 -m unittest discover -s test -p "test_logic.py"    # 純邏輯單元測試
python3 -m unittest discover -s test -p "test_metrics.py"  # Prometheus 指標（需已安裝 requirements.txt）
journalctl -u AQDC_local -f        # 應每分鐘看到 "saved: [...]"
tail -f log/actor.log              # 應看到狀態切換與下指令的原因
.venv/bin/python healthcheck.py && echo OK   # 各表資料都新鮮則回傳 0
```

## Prometheus 指標（readSensor）

`readSensor.py` 每次成功解析序列埠資料，除了寫入 MySQL，也更新記憶體中的指標並在 `http://<host>:<port>/metrics` 提供
（只用標準函式庫 `http.server`，沒有額外套件）。指標更新與資料庫無關，資料庫失敗時仍會更新。

| 指標 | 標籤 | 來源 |
|---|---|---|
| `aqdc_temperature_celsius` | `sensor="ds18b20"｜"dht22"｜"mhz19b"` | 三張表的 `temperature` |
| `aqdc_humidity_percent` | `sensor="dht22"` | `home_dht22.humidity` |
| `aqdc_co2_ppm` | `sensor="mhz19b"` | `home_mhz19b.co2` |
| `aqdc_pm_ug_per_m3` | `size="pm1"｜"pm2_5"｜"pm10"` | `home_pms7003` |
| `aqdc_last_reading_timestamp_seconds` | `sensor="ds18b20"｜"dht22"｜"mhz19b"｜"pms7003"` | 該感測器最後一次成功讀取的 Unix 時間 |

- 都是 gauge。感測器讀不到（`null`、超出範圍被拒絕）時保留舊值與舊時間戳記，不編造資料；從未讀到過的感測器完全不輸出。
  判斷資料是否過期請看 `aqdc_last_reading_timestamp_seconds`。
- 對照表在 `sensor_metrics.py` 的 `VALUE_METRICS` / `TIMESTAMP_SENSORS`，是明確列舉，不是依欄位名稱產生。
- **位址設定**：預設 `127.0.0.1:9106`。在 `setting/AQDC-home.json` 加 `"metrics": {"host": "<Pi 的 Tailscale IP>", "port": 9106}`，
  或用環境變數 `AQDC_METRICS_HOST` / `AQDC_METRICS_PORT`（優先於設定檔）。部署到 Pi 時請綁 Tailscale IP（`tailscale ip -4`），
  Portal 的 Prometheus 透過 Tailscale 抓取。**不要綁 `0.0.0.0`**——程式會拒絕萬用位址並關閉端點。
- 綁定失敗（例如開機時 Tailscale 尚未就緒）只記錄錯誤並每 30 秒重試，不影響讀感測器的主迴圈；
  `AQDC_local.service` 也加了 `After=/Wants=tailscaled.service`。
- 驗證：`curl http://<Tailscale IP>:9106/metrics`，數值應與各表最新一筆一致。

## 除濕機：自動開關排程與開 / 關機鍵（Portal 可設定）

Portal 提供三個控制：**自動開關的啟用開關**、排程時段、**開機鍵 / 關機鍵**。

### 自動開關（`actor_RD-200HH1_botton`，單列）

| 欄位 | 預設 | 說明 |
|---|---|---|
| `auto_enabled` | 1 | 1 = 啟用自動開關；0 = 完全停用（例如窗戶沒關時），actor 不會自動開也不會自動關 |
| `auto_start_time` | `10:00:00` | 排程開始（含） |
| `auto_end_time` | `17:00:00` | 排程結束（不含）；開始 > 結束代表跨午夜；相等代表空時段（永不自動） |

- 自動開 / 關（依濕度、`AWAY_ONLY` 在家關機）只在「已啟用且位於排程內」時作用；排程外或停用時不自動開也不自動關（機器開著就維持開著）。
- 風速 / 濕度設定的套用不受影響，只是不碰開關。時間取 Pi 的本地時區；修改後最多 1 分鐘生效，不必重啟。
- `power`（0 = 每分鐘強制保持關機）與 `auto_turn_off` 是管理用的舊欄位，Portal 不需要也不應該改。

### 開機鍵 / 關機鍵（`actor_command`，一次性指令）

Portal 每按一次鍵就 `INSERT` 一列（`command` = `on` 或 `off`），actor 每分鐘檢查，**每個指令只送一次**，結果寫回 `status`：

| `status` | 意義 |
|---|---|
| `pending` | 等待 actor 執行（預設） |
| `done` | 已送出（`done_time` 為時間） |
| `expired` | 超過 `COMMAND_TTL_SECONDS`（預設 600 秒）還沒成功送出（例如雲端離線）而作廢，**不會**事後突然動作 |
| `superseded` | 同時有多個等待中的指令時，只執行最新一筆，較舊的標記此狀態 |
| `invalid` | `command` 不是 on / off |

- 送出失敗（雲端錯誤）時，在有效時間內下一輪會再試，成功才標記 `done`；不受「同一指令 3 分鐘內不重送」的冷卻限制，也不受濕度最短間隔限制。
- 指令不管目前狀態都會送（機器已是開著時按開機鍵也會送一次）。
- **注意**：按鍵不會停用自動開關。若自動開關仍在作用中，之後的判定（每 `CONTROL_INTERVAL_MINUTES`）可能依濕度把機器再切回去；要手動長時間開 / 關，請先把 `auto_enabled` 設為 0。
- 機器開關狀態的變化（含按鍵造成的，原因 `portal`）會記錄在 `actor_switch_log`。

### 資料庫（一次性建立）

```sql
ALTER TABLE `actor_RD-200HH1_botton`
  ADD COLUMN `auto_enabled` TINYINT(1) NOT NULL DEFAULT 1,
  ADD COLUMN `auto_start_time` TIME NOT NULL DEFAULT '10:00:00',
  ADD COLUMN `auto_end_time` TIME NOT NULL DEFAULT '17:00:00';

CREATE TABLE `actor_command` (
  `id` INT AUTO_INCREMENT PRIMARY KEY,
  `time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `command` VARCHAR(8) NOT NULL,                      -- on / off
  `status` VARCHAR(12) NOT NULL DEFAULT 'pending',
  `done_time` DATETIME NULL,
  KEY (`status`)
);
```

（若資料庫已有 `auto_enabled` / `auto_start_time` / `auto_end_time`，只需建 `actor_command`。）

Portal 建議使用專用帳號，欄位層級授權，不能改 `power`、`auto_turn_off`，也不能自己改指令狀態：

```sql
CREATE USER 'portal'@'<Portal 連線來源>' IDENTIFIED BY '...';
GRANT SELECT, UPDATE (`auto_enabled`, `auto_start_time`, `auto_end_time`) ON `<db>`.`actor_RD-200HH1_botton` TO 'portal'@'<來源>';
GRANT SELECT, INSERT (`command`) ON `<db>`.`actor_command` TO 'portal'@'<來源>';
GRANT SELECT ON `<db>`.`actor_switch_log` TO 'portal'@'<來源>';
```

### 開關紀錄（Grafana 顯示用）

`actor.py` 偵測到機器開關狀態改變（含手動操作、啟動時的第一次讀取）就寫一列到 `actor_switch_log`；寫入失敗只記 log，不影響控制。

```sql
CREATE TABLE `actor_switch_log` (
  `time` DATETIME NOT NULL,
  `switch` TINYINT(1) NOT NULL,          -- 1 = 開機, 0 = 關機
  `reason` VARCHAR(32) NOT NULL,         -- humidity / home / always_on / keep_off / manual / startup
  `humidity` FLOAT NULL,                 -- 當時的室內濕度
  KEY (`time`)
);
```

Grafana「AQDC dashboard」加了「除濕機開關」的 annotation（所有時序圖上的垂直標記）與狀態時間軸面板，用 `grafana/add_dehumidifier_switch.py` 套用（見該檔開頭說明）。

## 日誌與維運

- 每個程式寫 `./log/<name>.log`（每月輪替、保留一年），也可用 `journalctl -u <service>` 查看。
- 感測器被拒絕的數值會出現在 `readSensor.log` 的 `rejected:`，經常出現代表接線或感測器有問題。
- `actor.py` 不會每分鐘覆蓋手動操作：只有狀態改變、或資料庫內該狀態的設定被改過時才會下風速 / 濕度指令。
  但電源按鈕設為關閉（`power=0`）時會強制關機。

## 已知限制

見 [CHANGELOG.md](CHANGELOG.md) 的「未處理」：Arduino 的 PMS 被動模式與 MH-Z19B 自動校正、電錶 OCR 的脆弱性、`api/` 尚未審查。

## 參考資料來源

- 空品 https://data.moenv.gov.tw/ 、氣象 https://opendata.cwa.gov.tw/
- [LibJciHitachi](https://github.com/qqaatw/LibJciHitachi)

## 氣象署測站設定

`AQDC-home.json` 的 `cwa.stations` 列出要抓的測站，每個測站寫入各自的資料表（`cwa_Home` 的主鍵只有 `DateTime`，不能混存多個測站）：

```json
"stations": [
    {"id": "CAD090", "label": "home", "table": "cwa_Home"},
    {"id": "C0D660", "label": "work", "table": "cwa_Work"}
]
```

新增測站的資料表前先建表：`CREATE TABLE cwa_work LIKE cwa_home;`（Linux 上請對應實際大小寫，並加進 `table_names`）。
測站代碼可從 `O-A0001-001`（自動氣象站，含氣壓）的回應中依座標找最近的；沒有 `stations` 時使用舊的 `cwa.params.StationId`。

## Grafana 儀表板

`grafana/dashboards/` 放以檔案管理的儀表板（目前有「AQDC 工作地點」，顯示 `cwa_work` 與家的對照）。載入方式：

```bash
sudo mkdir -p /var/lib/grafana/dashboards/aqdc && sudo cp grafana/dashboards/*.json /var/lib/grafana/dashboards/aqdc/   # Grafana 讀不到 /home，要複製過去
sudo cp grafana/provisioning/aqdc.yaml /etc/grafana/provisioning/dashboards/aqdc.yaml
sudo systemctl restart grafana-server
```

儀表板使用 uid `ce6f0117-7784-48fe-9533-b8fd61f4d132` 的 MySQL 資料來源；若你的資料來源 uid 不同，請在 JSON 中全部取代。
資料來源的位址請設成 `127.0.0.1:3306`（與 Grafana 在同一台 Pi 時）。因為是檔案管理（`allowUiUpdates: false`），要修改請改 JSON 檔再重新載入。

## 電子紙（Pico W + Pico-ePaper-5.65）

rpi4-4g 查資料並畫成 600x448、7 色的圖，Pico W 用 HTTP 下載後顯示；Pico 不連資料庫，也不存字型。
畫面：室內外目前溫溼度（下方的範圍：室內為今天實測，室外為氣象署未來 24 小時逐時預報）、室內 CO₂ 與室內外 PM2.5、昨天到未來 3 天的室外溫溼度線（同一張圖，左刻度溫度、右刻度溼度；實線觀測、虛線預報）、
每天的雨、今天的行程與待辦。
昨天與今天用實測日雨量分小 / 中 / 大雨，之後依氣象署預報只分有雨 / 無雨。

### 硬體與官方資料（微雪 Waveshare）

| 項目 | 連結 |
|---|---|
| 電子紙 Pico-ePaper-5.65（SKU 20299，**官網標示已停產**） | [產品頁](https://www.waveshare.net/shop/Pico-ePaper-5.65.htm)、[中文 wiki](https://www.waveshare.net/wiki/Pico-ePaper-5.65)、[英文 wiki](https://www.waveshare.com/wiki/Pico-ePaper-5.65) |
| Raspberry Pi Pico W（RP2040，SKU 23108） | [產品頁](https://www.waveshare.net/shop/Raspberry-Pi-Pico-W.htm)、[中文 wiki](https://www.waveshare.net/wiki/Raspberry_Pi_Pico_W)、[英文 wiki](https://www.waveshare.com/wiki/Raspberry_Pi_Pico_W) |
| 電子紙文件與範例 | [原理圖](https://www.waveshare.net/w/upload/c/c3/Pico-ePaper-5.65.pdf)、[規格書](https://www.waveshare.net/w/upload/7/7a/5.65inch_e-Paper_%28F%29_Sepecification.pdf)、[範例程式（GitHub）](https://github.com/waveshare/Pico_ePaper_Code) |

英文 wiki 的「Image Processing」寫解析度 800×480，與這片面板不符；正確是 600×448。

腳位（電子紙 → Pico W）：DIN → GP11、CLK → GP10、CS → GP9、DC → GP8、RST → GP12、BUSY → GP13、VCC → VSYS、GND → GND。
MicroPython 的 `SPI(1)` 預設把 GP8 當 MISO，必須先建立 SPI，再把 GP8（DC）設為輸出。

### 程式

| 檔案 | 用途 |
|---|---|
| `pico_epaper/today.py` | 查資料庫與氣象署 |
| `pico_epaper/agenda.py` | 讀取今天的行事曆（iCal）與待辦（Google Tasks、待辦檔） |
| `pico_epaper/gtasks.py`、`gtasks_auth.py`、`setup-google-tasks.ps1` | 讀取 Google Tasks（唯讀）、取得授權、從 Windows 執行授權的腳本 |
| `pico_epaper/render.py` | 用 Pillow 畫圖；預覽：`.venv/bin/python -m pico_epaper.render out.png [--data 資料.json]` |
| `pico_epaper/server.py` | 每 10 分鐘畫一張（:08、:18 … :58，比 Pico 下載早 2 分鐘），提供 `GET /epaper.bin` |
| `pico_epaper/show-today.ps1`、`epd5in65f_stream.py` | 從 Windows 經 USB 手動更新：由主機畫圖，再傳到 Pico（不寫入 Pico 的 flash）；可用 `-FontFile` 等參數換字型 |

### 安裝

```bash
.venv/bin/python -m pip install -r requirements.txt
mkdir -p pico_epaper/fonts     # 放入 NotoSansTC-VF.ttf（SIL OFL 1.1，不進版控）
( umask 077; cp setting_example/AQDC-epaper-default.json setting/AQDC-epaper.json )
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # 填入 token
sudo cp service/AQDC_epaper.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now AQDC_epaper
```

### Pico W 端（Wi-Fi 自動更新）

| 檔案 | 用途 |
|---|---|
| `pico_epaper/pico/main.py`、`epaper_client.py` | 開機自動執行；在樹莓派指定的整點（`update_hours`），或每 30 分鐘（0 分與 30 分）下載、核對 SHA-256、刷新 |
| `pico_epaper/pico/epd5in65f.py` | 面板驅動（USB 更新也用這一份） |
| `pico_epaper/install-pico.ps1`、`pico-serial.ps1` | 經 USB 備份並安裝；先核對再替換 |
| `pico_epaper/waiting_image.py` | 把黑白線稿修復成開機圖，並產生問題畫面 |

```powershell
./pico_epaper/install-pico.ps1 -SshHost pi@rpi4-4g -Ssid MyWiFi   # 密碼會隱藏輸入；已設定過可省略 -Ssid
```

- 安裝前會備份 Pico 上的所有檔案。**備份與 Pico 上的 `epaper_config.json` 都有明文的 Wi-Fi 密碼與下載金鑰**，請妥善保管、不要進版控。
- Pico W 只支援 2.4 GHz。Wi-Fi 只在下載時開啟，刷新前就關閉。
- **畫面流程**：插電後馬上顯示開機圖；等滿 180 秒（面板的最短刷新間隔）才下載資料，核對完成後換成正常頁面，**全程約 4 分鐘**。請不要在 3 分鐘內反覆插拔電源。
- **問題畫面**：同一張圖，上方文字換成問題與處理提示（找不到 Wi-Fi、密碼錯誤、連不到樹莓派、金鑰不符等 12 種，文字在 `waiting_image.py` 的 `MESSAGES`）。
  開機後還沒成功過，第一次失敗就顯示；成功過則連續失敗 3 次才顯示，避免短暫斷線蓋掉資料。問題改變或滿 24 小時才重畫。面板本身故障時無法顯示。
- **重試**：失敗後 3、5、10 分鐘重試（之後都是 10 分鐘）；連續失敗 12 次就重開機，無線晶片卡住（`EPERM`）時是 3 次。程式自動重開機時不再顯示開機圖。
- **圖檔**：`pico_epaper/assets/screens.bin`（不進版控；沒有這個檔就保留原畫面）。在裝有 Pillow 的主機產生，再放進 `assets/` 並重新安裝：
  `python -m pico_epaper.waiting_image 原圖 預覽資料夾 screens.bin --title 文字 [--title-bottom 0.18]`
- 用 `show-today.ps1` 經 USB 更新後，Pico 會停在 REPL 以保留畫面；至少等 3 分鐘再重新插電，就會恢復自動更新。
- **供電**：用穩定的 5V USB 充電器（1A 以上）接 Pico W 的 Micro-USB。插在 rpi4-4g 的 USB 也可以（只用來供電，資料仍走 Wi-Fi）。
  不建議用行動電源（電流太小時可能自動關閉）。直接用電池供電只能撐約 2～3 週，需要再加定時斷電電路（尚未實作）。
- **省電**：下載後用 `deinit()` 切斷無線晶片電源；等待時用 `machine.lightsleep`。
  實測 lightsleep 時 USB 序列埠沒有回應（Windows 顯示「連結到系統的某個裝置失去作用」），要先拔插 USB，安裝腳本才能在開機瞬間接手。
  USB 供電時省下的電很少，建議安裝時加 `-LightSleep off`（`on` 可改回；不加則保留原設定）。
  在 `epaper_config.json` 加 `"wifi_power_off": false` 或 `"light_sleep": false`，可以個別關閉這兩項。
  如果改版後 Wi-Fi 常常連不上，先關閉 `wifi_power_off`。
- **更新時間**：成功後對齊時間點下載：間隔 30 分鐘是每小時的 0 分與 30 分，15 分鐘是 0、15、30、45 分，120 分鐘是偶數整點。
  Pico 沒有網路校時，時間取自樹莓派回應的 `Date` 標頭（台北時間）；間隔不能整除一天時，改用固定間隔。
  失敗後的重試（3、5、10 分鐘）不對齊；離下一個時間點不到 3 分鐘時，等再下一個。加 `"align": false` 可以關閉對齊。
- **依時段更新**：在樹莓派的 `setting/AQDC-epaper.json` 設 `"update_hours"`（台北時間的整點清單），
  例如 `[0, 3, 6, 7, 8, 9, 12, 15, 18, 21]` 是 06～09 點每小時、其他時間每 3 小時，一天刷新 10 次（每 30 分鐘是 48 次）。
  樹莓派在回應帶 `X-Next-Update`（秒），Pico 照著在下一個整點下載，所以改時段只要改樹莓派的設定並重啟 `AQDC_epaper`，不用重裝 Pico。
  沒有這個設定，或 Pico 是舊版程式，就維持上面的固定間隔。
- 測試：`.venv/bin/python -m unittest discover -s test -p "test_pico_client.py"`

### 行事曆與待辦

- **行事曆**：把 iCal 私人網址填進 `setting/AQDC-epaper.json` 的 `calendar_urls`（可填多個），再重啟服務。支援重複行程，時間以台北時間顯示。
  只接受 `https://` 或 `webcal://`（會改用 https），不跟隨轉址。
  **這個網址等於密碼**，拿到的人就能看到整個行事曆：設定檔權限要維持 600、不要進版控；外洩時請在行事曆服務重設網址。程式不會把它寫進 log。
- **待辦**：編輯 `setting/epaper-todo.txt`，一行一項；`#` 開頭是註解，`[x]` 開頭是已完成（不顯示）。不用重啟，下次畫圖（最多 10 分鐘）就會更新到圖片。
- **Google Tasks**：設定方式見下一節。順序是逾期（紅字）→ 今天到期 → 沒有日期，未來才到期的不顯示；後面接著待辦檔的項目。
  Google 的 API 不提供待辦的時間，只有日期。讀取失敗或授權失效時，會在「待辦事項」旁邊用紅字標示，待辦檔的項目仍會顯示。
- 每區最多 4 行，放不下會顯示「還有 N 項」（行程會先省略已結束的）。行事曆讀不到時顯示「行事曆讀取失敗」，不會當成沒有行程。emoji 不顯示。
- 行程與待辦會直接顯示在電子紙上，也會經未加密的區網 HTTP 傳送，不要放不想讓人看到的內容。

### Google Tasks

只需設定一次，需要自己登入 Google 操作（選單名稱可能會變）：

1. 到 [Google Cloud Console](https://console.cloud.google.com/) 建立專案，再[啟用 Google Tasks API](https://console.cloud.google.com/flows/enableapi?apiid=tasks.googleapis.com)。
2. **Google Auth platform → Branding → Get started**：填應用程式名稱與 email。**Audience** 選 **Personal（個人模式）**：只給自己用，不需審核，授權也沒有 7 天期限；**選了就不能改成其他模式**。
   沒有 Personal 可選時，選 **External**，再按 **Publish app** 改成正式版。停在「測試中」的話，授權 7 天後會失效；改成正式版之後要重新授權。
3. **Data Access → Add or remove scopes**：加入 `https://www.googleapis.com/auth/tasks.readonly`。
4. **Clients → Create client → Desktop app**，下載 JSON。
5. 在 Windows 用 PowerShell 7 執行，並在瀏覽器登入、允許查看工作：
   ```powershell
   ./pico_epaper/setup-google-tasks.ps1 -SshHost pi@rpi4-4g -ClientJson $HOME\Downloads\client_secret_xxx.json
   ```
6. 看到「授權完成並已測試」後，刪除下載的 JSON。不用重啟服務，10 分鐘內會更新到圖片。

- 授權存在主機的 `setting/google-tasks.json`（權限 600），**等於密碼**，不要分享或放進版控。權限只有讀取 Tasks，不能修改。
- 登入結果經 SSH 通道送回主機，只在 127.0.0.1 接收，並使用 PKCE 與 state。
- 停用：到 [Google 帳戶的第三方連結](https://myaccount.google.com/connections)移除這個應用程式，再刪除 `setting/google-tasks.json`。
- 官方說明：[桌面應用程式的 OAuth](https://developers.google.com/identity/protocols/oauth2/native-app)、[什麼情況不需審核](https://support.google.com/cloud/answer/13464323)、[發布狀態與期限](https://support.google.com/cloud/answer/15549945)。

### 設定與限制

- **空氣品質**：CO₂、室內 PM2.5 超過 15 分鐘沒更新，或室外 PM2.5 超過 3 小時沒更新，就顯示「—」（室外會標出資料時間）。
  即時值達到 `render.co2_alert_ppm`（預設 1000）或 `render.pm25_alert`（預設 35）時用紅字。這兩個數字借用室內空品標準，但標準看的是 8 小時與 24 小時平均，所以紅字只是提醒，不代表超標。
  CO₂ 偏高、而且室外 PM2.5 低於門檻時，才會建議開窗。畫面寫成「CO2」，因為 Noto Sans TC 沒有「₂」。

- **換字型**：改 `render.font_file`（文字）與 `render.number_font_file`（大數字），再重啟服務。`*_weight` 只對可變字型有效。
- **存取限制**：只綁 `host`（不接受 0.0.0.0），來源須在 `allowed_network`，並帶 `Authorization: Bearer <token>`。
  HTTP 沒有加密，只能在家裡的區網使用，不要在路由器轉發 8095。請在路由器固定 `host` 這個 IP。
- **回應**：成功為 200，內容 134400 bytes（每像素 4 bit，左邊像素在高 4 位元）與 `X-SHA256`，核對後再刷新。
  401 = token 錯、403 = 來源不允許、503 = 還沒有圖或超過 `max_age_minutes` 沒更新（應保留原畫面）。
- **面板限制**：兩次刷新至少間隔 180 秒，至少每 24 小時刷新一次，刷新後進入 sleep。
- **測試**：`.venv/bin/python -m unittest discover -s test -p "test_epaper.py"`
