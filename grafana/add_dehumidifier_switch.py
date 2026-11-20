#!/usr/bin/env python3
"""在 Grafana 既有的「AQDC dashboard」（uid g7u960kRz，UI 建立、存在 grafana.db）加入除濕機開關變化：

  1. dashboard annotation「除濕機開關」：所有時序圖（濕度、溫度、CO2…）上出現開 / 關的垂直標記
  2. 狀態時間軸面板「除濕機開關」（左下角空位）

資料來自 actor_switch_log（見 README「開關紀錄」）。可重複執行（已存在就更新，不會重複加）。

用法（在 Grafana 所在主機，需 root 才讀得到 grafana.db；執行前請先備份 grafana.db）：
    sudo systemctl stop grafana-server
    sudo cp /var/lib/grafana/grafana.db /home/pi/grafana.db.bak
    sudo python3 grafana/add_dehumidifier_switch.py /var/lib/grafana/grafana.db
    sudo systemctl start grafana-server
"""
import json
import sqlite3
import sys
import time

DASHBOARD_UID = "g7u960kRz"
DATASOURCE = {"type": "mysql", "uid": "ce6f0117-7784-48fe-9533-b8fd61f4d132"}
PANEL_ID = 20
ANNOTATION_NAME = "除濕機開關"

ANNOTATION_SQL = (
    "SELECT time AS time, "
    "CONCAT(CASE `switch` WHEN 1 THEN '除濕機開機' ELSE '除濕機關機' END, ' (', reason, ')') AS text, "
    "reason AS tags "
    "FROM actor_switch_log WHERE $__timeFilter(time) ORDER BY time"
)

# 範圍開始前的最後一個狀態也要帶進來，時間軸一開始才不會是空白
PANEL_SQL = (
    "(SELECT $__timeFrom() AS time, `switch` AS `除濕機` FROM actor_switch_log "
    "WHERE time < $__timeFrom() ORDER BY time DESC LIMIT 1) "
    "UNION ALL "
    "(SELECT time, `switch` AS `除濕機` FROM actor_switch_log WHERE $__timeFilter(time)) "
    "ORDER BY time"
)

ANNOTATION = {
    "datasource": DATASOURCE,
    "enable": True,
    "iconColor": "orange",
    "name": ANNOTATION_NAME,
    "rawQuery": ANNOTATION_SQL,
    "target": {"editorMode": "code", "format": "table", "rawQuery": True,
               "rawSql": ANNOTATION_SQL, "refId": "Anno"},
}

PANEL = {
    "id": PANEL_ID,
    "type": "state-timeline",
    "title": "除濕機開關",
    "datasource": DATASOURCE,
    "gridPos": {"h": 4, "w": 12, "x": 0, "y": 8},
    "targets": [{"datasource": DATASOURCE, "editorMode": "code", "format": "time_series",
                 "rawQuery": True, "rawSql": PANEL_SQL, "refId": "A"}],
    "fieldConfig": {
        "defaults": {
            "color": {"mode": "thresholds"},
            "custom": {"fillOpacity": 70, "lineWidth": 0},
            "mappings": [{"type": "value", "options": {
                "0": {"text": "關", "color": "#808080", "index": 0},
                "1": {"text": "開", "color": "green", "index": 1}}}],
            "thresholds": {"mode": "absolute", "steps": [{"color": "green", "value": None}]},
        },
        "overrides": [],
    },
    "options": {"mergeValues": True, "showValue": "auto", "alignValue": "center",
                "rowHeight": 0.9, "legend": {"showLegend": False},
                "tooltip": {"mode": "single", "sort": "none"}},
}


def patch(dashboard):
    annotations = dashboard.setdefault("annotations", {}).setdefault("list", [])
    annotations[:] = [a for a in annotations if a.get("name") != ANNOTATION_NAME] + [ANNOTATION]
    panels = dashboard.setdefault("panels", [])
    panels[:] = [p for p in panels if p.get("id") != PANEL_ID] + [PANEL]
    return dashboard


def main(path):
    con = sqlite3.connect(path)
    row = con.execute("SELECT id, data, version FROM dashboard WHERE uid=?",
                      (DASHBOARD_UID,)).fetchone()
    if row is None:
        sys.exit(f"dashboard {DASHBOARD_UID} not found")
    dash_id, data, version = row
    dashboard = patch(json.loads(data))
    dashboard["version"] = version + 1
    con.execute("UPDATE dashboard SET data=?, version=?, updated=? WHERE id=?",
                (json.dumps(dashboard, ensure_ascii=False), version + 1,
                 time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), dash_id))
    con.commit()
    print(f"dashboard {DASHBOARD_UID}: version {version} -> {version + 1}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
