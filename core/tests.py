from django.test import TestCase


class HealthEndpointTests(TestCase):
    def test_health(self):
        response = self.client.get('/api/v1/core/health')
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body['success'])
        self.assertEqual(body['data']['status'], 'healthy')
