"""Launch the AstroTrade dashboard.

Usage:  python run_astro_trade.py
Opens http://localhost:8100  (override with ASTRO_PORT).
"""
import os

import uvicorn

if __name__ == "__main__":
    port = int(os.environ.get("ASTRO_PORT", "8100"))
    uvicorn.run("astro_trade.app:app", host="0.0.0.0", port=port, reload=False)
