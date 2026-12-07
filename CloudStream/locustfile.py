from locust import HttpUser, task, between
class Viewer(HttpUser):
    wait_time=between(1,3)
    @task(4)
    def feed(self): self.client.get('/api/videos')
    @task(1)
    def health(self): self.client.get('/api/health')
