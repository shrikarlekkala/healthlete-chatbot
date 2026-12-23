import uvicorn
import os
import subprocess
import platform
from dotenv import load_dotenv

load_dotenv()

API_HOST = os.getenv("API_HOST", "0.0.0.0")
API_PORT = int(os.getenv("API_PORT", "8000"))
ENVIRONMENT = os.getenv("ENVIRONMENT", "development")
# DEBUG=true shows all logs in `pm2 logs`; false (default) shows only errors.
DEBUG = os.getenv("DEBUG", "false").strip().lower() in ("true", "1", "yes")

if __name__ == "__main__":
    print(f"Starting HealthLete IQ API on {API_HOST}:{API_PORT} [{ENVIRONMENT}]...", flush=True)
    
    # Gunicorn does not support Windows natively. 
    # Use standard Uvicorn on Windows, or when in development mode.
    if ENVIRONMENT == "development" or platform.system() == "Windows":
        uvicorn.run("app.main:app", host=API_HOST, port=API_PORT, reload=True)
    else:
        # Run Gunicorn + Uvicorn Workers in Production
        workers = os.getenv("WORKERS", "4")
        cmd = [
            "gunicorn", 
            "app.main:app",
            "--workers", workers,
            "--worker-class", "uvicorn.workers.UvicornWorker",
            "--bind", f"{API_HOST}:{API_PORT}",
            # Gunicorn's own messages (worker start, crash, timeout) to stdout for pm2 logs.
            "--error-logfile", "-",
            "--log-level", "info" if DEBUG else "error",
        ]
        print(f"Running Gunicorn: {' '.join(cmd)}", flush=True)
        # Unbuffered, so every log line reaches pm2 right away instead of in late batches.
        subprocess.run(cmd, env={**os.environ, "PYTHONUNBUFFERED": "1"})
