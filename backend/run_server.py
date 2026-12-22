"""Windows entrypoint: psycopg requires the selector event loop."""
import asyncio
import sys
import os
import uvicorn
from pathlib import Path
from dotenv import load_dotenv

if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

if __name__ == '__main__':
    load_dotenv(Path(__file__).with_name('.env'))
    uvicorn.run('app.main:app', host='127.0.0.1', port=int(os.getenv('FUSION_PORT','8015')), loop='asyncio:SelectorEventLoop')
