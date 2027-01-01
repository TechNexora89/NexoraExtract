import os, threading, webbrowser
import uvicorn
if __name__=="__main__":
    if os.environ.get("NEXORA_NO_BROWSER")!="1":threading.Timer(1.5,lambda:webbrowser.open("http://127.0.0.1:8767")).start()
    uvicorn.run("nexoraextract.app:app",host="127.0.0.1",port=8767)
