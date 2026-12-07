"""Minimal real provider probe; never print credentials or raw error bodies."""
import asyncio
import argparse
import httpx
from app.core.config import get_settings


async def main():
    s = get_settings()
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', default=s.CONTENT_LLM_MODEL)
    model = parser.parse_args().model
    base = s.CONTENT_LLM_BASE_URL.rstrip('/')
    print('BASE_URL', base)
    print('MODEL', model)
    print('KEY_CONFIGURED', bool(s.CONTENT_LLM_API_KEY.strip()))
    headers = {'Authorization': 'Bearer ' + s.CONTENT_LLM_API_KEY}
    async with httpx.AsyncClient(timeout=60.0) as client:
        try:
            response = await client.get(base + '/models', headers=headers)
            print('MODELS_HTTP', response.status_code)
            if response.status_code == 200:
                ids = [item.get('id') for item in response.json().get('data', [])]
                print('REQUESTED_MODEL_LISTED', model in ids)
                print('DEEPSEEK_MODELS', [name for name in ids if 'deepseek' in str(name).lower()])
        except Exception as exc:
            print('MODELS_ERROR', type(exc).__name__)
        try:
            response = await client.post(base + '/chat/completions', headers=headers,
                json={'model': model, 'messages': [{'role': 'user', 'content': 'Reply only OK.'}],
                      'max_tokens': 32, 'stream': False})
            print('CHAT_HTTP', response.status_code)
            body = response.json()
            if response.status_code == 200:
                print('RETURNED_MODEL', body.get('model'))
                choice = body.get('choices', [{}])[0]
                content = choice.get('message', {}).get('content')
                print('CONTENT', str(content)[:120])
                print('FINISH_REASON', choice.get('finish_reason'))
                print('USAGE', body.get('usage'))
            else:
                error = body.get('error', {})
                if isinstance(error, dict):
                    print('ERROR_TYPE', str(error.get('type', ''))[:100])
                    print('ERROR_CODE', str(error.get('code', ''))[:100])
                print('CHAT_RESULT', 'REJECTED')
        except Exception as exc:
            print('CHAT_ERROR', type(exc).__name__)


if __name__ == '__main__':
    asyncio.run(main())
