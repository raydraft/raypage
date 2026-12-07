"""Check configured APIs using fictional text only; may incur inference charges."""
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.inference import InferenceError, get_config_status, post
from backend.rag import _embed
import json


def main():
    try:
        status = get_config_status()
        if not status['configured']:
            raise InferenceError('KI-Einrichtung unvollständig. Bitte Endpunkte, Modelle und API-Schlüssel prüfen.')
        vectors = _embed(['Fiktiver Verbindungstest. Stromkosten: 100 Euro.'])
        print(f'Embeddings: OK, {len(vectors[0])} Dimensionen.')
        result = post('/chat/completions', {'messages': [
            {'role': 'system', 'content': 'Antworte ausschließlich mit JSON: {"ok": true}.'},
            {'role': 'user', 'content': 'Fiktiver Verbindungstest.'}],
            'response_format': {'type': 'json_object'}, 'max_tokens': 1024})
        if json.loads(result['choices'][0]['message']['content']) != {'ok': True}:
            raise ValueError()
        print('Chat und JSON-Ausgabe: OK. Es wurden keine Archivdokumente übertragen.')
    except InferenceError as exc:
        sys.exit(str(exc))
    except (ValueError, KeyError, TypeError, IndexError):
        sys.exit('Das Chat-Modell hat kein gültiges Test-JSON geliefert. Modell und JSON-Unterstützung prüfen.')


if __name__ == '__main__':
    main()
