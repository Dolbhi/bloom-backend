from django.test import TestCase


class SchemaUrlTests(TestCase):
    """The OpenAPI schema (used by Swagger and FE type generation) must load with or without a trailing slash."""

    def test_schema_with_and_without_trailing_slash(self):
        for url in ("/api/v1/schema/", "/api/v1/schema"):
            with self.subTest(url=url):
                res = self.client.get(url)
                self.assertEqual(res.status_code, 200)
                self.assertIn("openapi", res.content.decode()[:200])

    def test_swagger_page_points_at_a_working_schema(self):
        res = self.client.get("/api/docs/")
        self.assertEqual(res.status_code, 200)
        self.assertIn("/api/v1/schema", res.content.decode())
