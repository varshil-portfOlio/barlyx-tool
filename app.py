"""Compatibility entry point: `python app.py` starts the FastAPI application."""
import os
import socket
import uvicorn

if __name__ == '__main__':
    preferred = int(os.getenv('PORT', '8000'))
    port = preferred
    for candidate in range(preferred, preferred + 20):
        with socket.socket() as sock:
            try:
                sock.bind(('127.0.0.1', candidate))
                port = candidate
                break
            except OSError:
                continue
    print(f'BARLYX CLIENT TOOL is starting at http://127.0.0.1:{port}')
    uvicorn.run('main:app', host='127.0.0.1', port=port, reload=False)
