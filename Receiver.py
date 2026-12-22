import json, sqlite3
import paho.mqtt.client as mqtt

BROKER = "localhost"
TOPIC = "wattwhy/home1/meter"

db = sqlite3.connect("wattwhy.db", check_same_thread=False)
db.execute("""CREATE TABLE IF NOT EXISTS readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT, topic TEXT, power_w REAL)""")
db.commit()

def on_connect(client, userdata, flags, reason_code, properties):
    print("Connected:", reason_code)
    client.subscribe(TOPIC)

def on_message(client, userdata, msg):
    text = msg.payload.decode()
    try:
        if text.strip().startswith("{"):
            power = float(json.loads(text)["power_w"])
        else:
            power = float(text)
    except Exception as e:
        print("Bad message:", text, e)
        return
    db.execute(
        "INSERT INTO readings (ts, topic, power_w) VALUES (datetime('now','localtime'), ?, ?)",
        (msg.topic, power))
    db.commit()
    print("Saved:", power, "W")

client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
client.on_connect = on_connect
client.on_message = on_message
client.connect(BROKER, 1883)
client.loop_forever()