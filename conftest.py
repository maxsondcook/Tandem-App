# Lets pytest import the app/ package from the repo root, and keeps tests offline.
import os

os.environ["LIVE_FEED"] = "0"            # don't start the Citi Bike poller in tests
os.environ["WEATHER"] = "0"              # plans under test don't call the weather API
os.environ.pop("GOOGLE_MAPS_API_KEY", None)
