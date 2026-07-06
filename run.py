import aiohttp
if not hasattr(aiohttp, "ClientConnectorDNSError"):
    class ClientConnectorDNSError(aiohttp.ClientConnectorError):
        pass
    aiohttp.ClientConnectorDNSError = ClientConnectorDNSError

import os
import sys
import subprocess
import uvicorn
from dotenv import load_dotenv

def main():
    print("=" * 60)
    print("           PollMe Application Runner & Scaffolder")
    print("=" * 60)
    
    # 1. Load configuration
    load_dotenv()
    
    # 2. Check dependencies
    required_packages = ["google-adk", "fastapi", "uvicorn", "python-dotenv", "pydantic", "fastmcp", "mcp"]
    missing_packages = []
    
    for pkg in required_packages:
        # Map packages to import names if necessary
        import_name = pkg.replace("-", ".") if pkg == "google-adk" else pkg
        try:
            __import__(import_name)
        except ImportError:
            missing_packages.append(pkg)
            
    if missing_packages:
        print(f"\n[!] Missing dependencies detected: {', '.join(missing_packages)}")
        print("    Please run the following command to install dependencies:")
        print("    pip install -r requirements.txt\n")
        
        # Ask to install them or just guide
        print("    Skipping auto-install. Please run the install command manually.")
        print("-" * 60)
    
    # 3. Check environment
    gemini_key = os.getenv("GEMINI_API_KEY")
    if not gemini_key or gemini_key == "your_gemini_api_key_here":
        print("\n[!] WARNING: GEMINI_API_KEY is not set or is still set to placeholder.")
        print("    The multi-agent system relies on Google Gemini models.")
        print("    Please create a copy of .env.example named .env and paste your API key there:")
        print("    GEMINI_API_KEY=AIzaSy...\n")
        print("-" * 60)

    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    
    print(f"\n[+] Starting FastAPI Web Server at http://{host}:{port}")
    print("[+] Serving Web Frontend at http://localhost:8000/")
    print("[+] Press Ctrl+C to terminate.")
    print("=" * 60 + "\n")
    
    try:
        uvicorn.run("server:app", host=host, port=port, reload=True)
    except KeyboardInterrupt:
        print("\n[+] Server terminated by user. Goodbye!")
    except Exception as e:
        print(f"\n[!] Error starting server: {e}")

if __name__ == "__main__":
    main()
