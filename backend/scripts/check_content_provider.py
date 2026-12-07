"""Check configured provider without exposing credentials."""
import asyncio
import httpx
from app.core.config import get_settings

async def main():
    s = get_settings()
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(s.CONTENT_LLM_BASE_URL.rstrip('/') + '/models',
                headers={'Authorization': 'Bearer ' + s.CONTENT_LLM_API_KEY})
            print('HTTP', response.status_code)
            if response.status_code == 200:
                print('REQUESTED_MODEL_LISTED', s.CONTENT_LLM_MODEL in [x.get('id') for x in response.json().get('data', [])])
                print('DEEPSEEK_MODELS', [x.get('id') for x in response.json().get('data', []) if 'deepseek' in str(x.get('id', '')).lower()])
    except Exception as exc:
        print('NETWORK_ERROR_TYPE', type(exc).__name__)

if __name__ == '__main__':
    asyncio.run(main())
