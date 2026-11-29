"""A placeholder for the investigator: receives Alertmanager's webhook and
prints one line per alert, so deliveries can be seen with `docker compose logs
alert-sink`. Replaced by the investigator's API in Phase 4.

Standard library only, so it runs on a plain Python image.
"""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer


class AlertHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        payload = json.loads(body)
        # One notification can carry several alerts of the same group
        for alert in payload.get("alerts", []):
            labels = alert.get("labels", {})
            print(
                json.dumps(
                    {
                        "status": alert.get("status"),
                        "alertname": labels.get("alertname"),
                        "job": labels.get("job") or labels.get("compose_service"),
                        "severity": labels.get("severity"),
                        "summary": alert.get("annotations", {}).get("summary"),
                        "startsAt": alert.get("startsAt"),
                        "endsAt": alert.get("endsAt"),
                    }
                ),
                flush=True,
            )
        self.send_response(200)
        self.end_headers()

    def log_message(self, format, *args):
        """Silence the default line per request; the alerts are printed above."""


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8080), AlertHandler).serve_forever()
