import unittest
from types import SimpleNamespace
from unittest.mock import patch

import app


class IngestLinkRouteTests(unittest.TestCase):
    def test_ingest_link_indexes_website_text(self):
        html = "<html><body><h1>Example</h1><p>This is a long enough article body for ingestion and indexing.</p></body></html>"

        with app.app.test_client() as client:
            with patch.object(app, "supabase", object()), \
                 patch("app.get_current_user", return_value=SimpleNamespace(id="user-1")), \
                 patch("app.requests.get") as mock_get, \
                 patch("app.chunk_text", return_value=["chunk-1"]), \
                 patch("app.embed_texts", return_value=[[0.1, 0.2]]), \
                 patch("app._store_document", return_value="doc-456") as store_mock:
                mock_get.return_value.raise_for_status.return_value = None
                mock_get.return_value.text = html
                mock_get.return_value.headers = {"content-type": "text/html; charset=utf-8"}
                response = client.post("/api/ingest/link", json={"url": "https://example.com"})

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["document_id"], "doc-456")
        self.assertEqual(payload["filename"], "https://example.com")
        self.assertGreater(payload["char_count"], 0)
        self.assertEqual(payload["chunk_count"], 1)
        self.assertTrue(payload["rag_enabled"])
        self.assertEqual(store_mock.call_count, 1)


if __name__ == "__main__":
    unittest.main()
