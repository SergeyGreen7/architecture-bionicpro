"""Локальный ответ crm.item.list с двумя страницами истории владения."""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer

TRANSFER = "2025-01-15T15:00:00+03:00"
START = "2024-01-01T00:00:00Z"
ITEMS = [
    dict(id=1, contactId=101, ufCrmProsthesisId="P-01", ufCrmOwnerId="pilot-a",
         ufCrmValidFrom=START, ufCrmValidTo=TRANSFER),
    dict(id=2, contactId=102, ufCrmProsthesisId="P-01", ufCrmOwnerId="pilot-b",
         ufCrmValidFrom=TRANSFER, ufCrmValidTo=None),
    dict(id=3, contactId=101, ufCrmProsthesisId="P-02", ufCrmOwnerId="pilot-a",
         ufCrmValidFrom=START, ufCrmValidTo=None),
]


class CRMHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/rest/crm.item.list.json":
            return self.send_error(404)
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if request["entityTypeId"] != 150:
            return self.send_error(400)
        start = request["start"]
        items = [{k: row[k] for k in request["select"]} for row in ITEMS[start:start + 2]]
        result = {"result": {"items": items}, "total": len(ITEMS)}
        if start + len(items) < len(ITEMS):
            result["next"] = start + len(items)
        payload = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8000), CRMHandler).serve_forever()
