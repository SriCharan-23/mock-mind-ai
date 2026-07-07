import unittest
from types import SimpleNamespace
from unittest.mock import patch

import app


class IngestTextRouteTests(unittest.TestCase):
    def test_ingest_text_indexes_pasted_content(self):
        text = "This is a long enough sample of pasted text for ingestion. " * 3

        with app.app.test_client() as client:
            with patch.object(app, "supabase", object()), \
                 patch("app.get_current_user", return_value=SimpleNamespace(id="user-1")), \
                 patch("app.chunk_text", return_value=["chunk-1"]), \
                 patch("app.embed_texts", return_value=[[0.1, 0.2]]), \
                 patch("app._store_document", return_value="doc-123") as store_mock:
                response = client.post("/api/ingest/text", json={"text": text})

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["document_id"], "doc-123")
        self.assertEqual(payload["filename"], "Pasted text")
        self.assertEqual(payload["char_count"], len(text.strip()))
        self.assertEqual(payload["chunk_count"], 1)
        self.assertTrue(payload["rag_enabled"])
        self.assertEqual(store_mock.call_count, 1)


if __name__ == "__main__":
    unittest.main()
