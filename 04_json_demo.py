import json

# 教學模擬資料，可直接執行，不需要連網。
payload = '{"records":[{"sitename":"中山","aqi":"68","pm2.5":"17.5"}]}'

data = json.loads(payload)
print("payload 型別：", type(payload))
print("data 型別：", type(data))
print("records 型別：", type(data["records"]))

record = data["records"][0]
print("測站：", record["sitename"])
print("AQI：", record["aqi"])
print("PM2.5：", record["pm2.5"])

# JSON 中有引號的數字，取出後是字串。
aqi = int(record["aqi"])
print("AQI 數值：", aqi, "型別：", type(aqi))
