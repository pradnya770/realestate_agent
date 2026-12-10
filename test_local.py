"""
Local test — open http://localhost:8000/talk in browser.
No Twilio, no Daily needed. Just mic + speakers.

Usage:
    python test_local.py
"""
import uvicorn
from dotenv import load_dotenv
load_dotenv()

if __name__ == "__main__":
    print("\n" + "="*50)
    print("  Real Estate Voice Agent — Local Test")
    print("  Open: http://localhost:8000/talk")
    print("="*50 + "\n")
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
