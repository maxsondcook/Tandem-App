"""Run Tandem locally: python app.py

Routes stay in app/main.py. Railway still starts that module with gunicorn.
"""

from app.main import app

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8000, debug=True)
