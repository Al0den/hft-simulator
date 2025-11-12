# Example Transcripts

Below are minimal end‑to‑end examples using the CMD and MD sockets directly. Use `socat` or `nc` for testing.

## CMD: Login and Book Snapshot
Shell 1 (market running):
```
$ nc -U /tmp/hft_cmd.sock
{"type":"request","ver":"1.0","msg_id":"1","op":"auth.login","payload":{}}
{"type":"response","ver":"1.0","msg_id":"...","corr_id":"1","op":"auth.login","payload":{"status":"ok","user":"u_1001","session":"s_1001","expires_in_ms":3600000},"ts":"2025-09-25T06:45:00.000Z"}
{"type":"request","ver":"1.0","msg_id":"2","op":"book.get","payload":{"sym":"AAPL","depth":10,"side":"both"}}
{"type":"response","ver":"1.0","msg_id":"...","corr_id":"2","op":"book.get","payload":{"sym":"AAPL","seq":42,"snapshot_id":"snap-1","bids":[["100","50"],["99","30"]],"asks":[["101","40"],["102","20"]]},"ts":"2025-09-25T06:45:01.000Z"}
```

## CMD: Place IOC Order
```
{"type":"request","ver":"1.0","msg_id":"3","op":"order.place","payload":{"sym":"AAPL","side":"buy","type":"limit","price":"101","qty":10,"tif":"IOC"}}
{"type":"response","ver":"1.0","msg_id":"...","corr_id":"3","op":"order.place","payload":{"status":"accepted","order_id":"123456","received_ts":"2025-09-25T06:45:02.123Z"},"ts":"2025-09-25T06:45:02.123Z"}
{"type":"event","ver":"1.0","msg_id":"...","op":"trade","route":"unicast","user":"u_1001","payload":{"sym":"AAPL","order_id":"123456","trade_id":"t-17","price":"101","qty":10,"side":"taker"},"ts":"2025-09-25T06:45:02.124Z"}
{"type":"event","ver":"1.0","msg_id":"...","op":"order.update","route":"unicast","user":"u_1001","payload":{"order_id":"123456","status":"filled","filled":10,"remain":0},"ts":"2025-09-25T06:45:02.125Z"}
```

## MD: Follow Deltas and Trades
Shell 2:
```
$ nc -U /tmp/hft_md.sock
{"type":"event","ver":"1.0","op":"book.delta","route":"broadcast","payload":{"sym":"AAPL","snapshot_id":"snap-1","seq":43,"prev_seq":42,"bids_upsert":[["101","30"]],"asks_upsert":[],"bids_remove":[],"asks_remove":[]},"ts":"..."}
{"type":"event","ver":"1.0","op":"trade.print","route":"broadcast","payload":{"sym":"AAPL","trade_id":"t-17","price":"101","qty":10,"ts_ns":1234567890,"side":"buyerAggressor"},"ts":"..."}
{"type":"event","ver":"1.0","op":"TRANSACTION","route":"broadcast","payload":{"sym":"AAPL","ts_ns":1234567890,"trade_id":"t-17","price":"101","qty":10,"maker_is_buy":false,"taker_is_buy":true,"maker_order_id":"...","taker_order_id":"123456"},"ts":"..."}
```

## CMD: Candles
```
{"type":"request","ver":"1.0","msg_id":"4","op":"candles.get","payload":{"sym":"AAPL","interval_ms":1000,"limit":10}}
{"type":"response","ver":"1.0","msg_id":"...","corr_id":"4","op":"candles.get","payload":{"sym":"AAPL","interval_ms":1000,"candles":[{"start_ns":...,"end_ns":...,"seq":1,"completed":true,"open":"100","high":"101","low":"99","close":"100","volume":50},...]},"ts":"..."}
```

