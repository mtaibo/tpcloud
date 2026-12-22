"""Hello's setup: run by the supervisor after every start, once. A real module wires its apps here
(API keys, folders, users); this one notes when it ran and how many accounts there are."""

import json
import os
import time
import urllib.request

time.sleep(1)  # the module's own services start alongside; a real setup waits for them
req = urllib.request.Request(
    os.environ["TPCLOUD_AUTH_URL"] + "/auth/modules/users",
    headers={"X-TPCloud-Module-Key": os.environ["TPCLOUD_MODULE_KEY"]},
)
with urllib.request.urlopen(req, timeout=10) as r:
    users = json.load(r)["users"]
with open(os.path.join(os.environ["TPCLOUD_DATA"], "setup.json"), "w") as f:
    json.dump({"ran_at": time.strftime("%Y-%m-%d %H:%M:%S"), "accounts": len(users)}, f)
print(f"setup done: {len(users)} accounts", flush=True)
