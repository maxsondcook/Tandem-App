# Lets pytest import the app/ package from the repo root, and keeps tests offline.
import os

os.environ["LIVE_FEED"] = "0"            # don't start the Citi Bike poller in tests
os.environ.pop("GOOGLE_MAPS_API_KEY", None)
