# Team 1: Smart Weather & High-Altitude Telemetry Station

Virtual end-to-end telemetry pipeline simulating an ESP32 sensor node streaming atmospheric data over Wi-Fi/MQTT into a Python and MySQL backend, visualized via Matplotlib and a live web dashboard.

## Live Simulation
* **Wokwi Project:** [telemetry-station](https://wokwi.com/projects/482829629095101441)(https://wokwi.com/projects/482829629095101441))
* **MQTT Broker:** `broker.hivemq.com:1883`
* **Topic:** `team1/telemetry/weather`
* **Publish Interval:** 2 seconds

## Telemetry JSON Contract
```json
{
  "device_id": "esp32-virtual-01",
  "temp_c": 24.6,
  "pressure_hpa": 985.4,
  "humidity_pct": 61.2,
  "altitude_m": 234.8
}
