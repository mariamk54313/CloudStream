# CloudStream | COM769 CW2
A short-video sharing application, with local and Azure storage modes.

## Quick start (Windows, macOS, Linux)
Install Docker Desktop and start it. Open a terminal in this folder:
```
docker build -t cloudstream .
docker volume create cloudstream-data
docker run --rm --name cloudstream -p 8000:8000 -v cloudstream-data:/app/data cloudstream
```
Open http://localhost:8000. Register a username and password (at least 8 characters), upload a video under 50 MB, then play it, like it and comment. The first 60 seconds are converted to MP4 and a thumbnail is extracted. The API explorer is at http://localhost:8000/docs.

### Without Docker
Install Python 3.12 and FFmpeg (ensure `ffmpeg -version` works). Run `python -m venv .venv`; activate with `.venv\Scripts\Activate.ps1` on Windows PowerShell or `source .venv/bin/activate` on macOS/Linux. Then:
```
python -m pip install -r requirements.txt pytest httpx locust
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```
Local data lives in `data/`. By default tokens expire at restart; set APP_SECRET to a random secret to persist sessions. Do not expose local mode publicly.

## Tests and evidence
Run `python -m pytest -q`. Integration test exercises registration, duplicate registration, invalid login, upload/transcoding, thumbnail and playback file retrieval, feed, unauthorized and duplicate likes, comments. FFmpeg must be available. The test creates temporary data.
Run `locust -f locustfile.py --host http://localhost:8000` and open http://localhost:8089. For reproducible read-load tests, seed a few videos, then run separately at 10, 50 and 100 users, stopping if errors/costs rise:
```
locust -f locustfile.py --headless -u 10 -r 2 -t 2m --host http://localhost:8000 --csv baseline
```
Repeat against the deployed HTTPS URL; compare p95 latency, requests/sec, errors and replica count. This script tests feed and health only, not upload throughput. No benchmark results are supplied or fabricated.

## Azure deployment (manual initial setup)
Azure mode is implemented but not tested against a real Azure account. Check your subscription, region, quotas and pricing first. ACR, Cosmos DB, storage, Container Apps and monitoring can incur charges. The commands below use Bash (Azure Cloud Shell or Git Bash), and require Azure CLI and access to create resources. Choose a unique lowercase suffix. Keep credentials private. The deployment uses one image serving both frontend and API rather than a separate static web hosting service.
```
az login
az extension add --name containerapp --upgrade
az provider register --namespace Microsoft.App
az provider register --namespace Microsoft.OperationalInsights
RG=cloudstream-rg
LOC=uksouth
SUFFIX=replace12345
ACR=csregistry$SUFFIX
ST=csmedia$SUFFIX
DB=csdb$SUFFIX
az group create -n "$RG" -l "$LOC"
az acr create -n "$ACR" -g "$RG" --sku Basic --admin-enabled true
az storage account create -n "$ST" -g "$RG" -l "$LOC" --sku Standard_LRS --allow-blob-public-access false
az cosmosdb create -n "$DB" -g "$RG" --locations regionName="$LOC" --capabilities EnableServerless
STCON=$(az storage account show-connection-string -n "$ST" -g "$RG" --query connectionString -o tsv)
DBCON=$(az cosmosdb keys list -n "$DB" -g "$RG" --type connection-strings --query 'connectionStrings[0].connectionString' -o tsv)
SECRET=$(openssl rand -hex 32)
az acr build -r "$ACR" -t cloudstream:v1 .
az containerapp env create -n cs-env -g "$RG" -l "$LOC"
PASS=$(az acr credential show -n "$ACR" --query 'passwords[0].value' -o tsv)
az containerapp create -n cloudstream -g "$RG" --environment cs-env --image "$ACR.azurecr.io/cloudstream:v1" --registry-server "$ACR.azurecr.io" --registry-username "$ACR" --registry-password "$PASS" --ingress external --target-port 8000 --cpu 1 --memory 2Gi --min-replicas 1 --max-replicas 3 --scale-rule-name http --scale-rule-http-concurrency 20 --secrets "storage=$STCON" "cosmos=$DBCON" "appsecret=$SECRET" --env-vars AZURE_STORAGE_CONNECTION_STRING=secretref:storage COSMOS_CONNECTION_STRING=secretref:cosmos APP_SECRET=secretref:appsecret
az containerapp show -n cloudstream -g "$RG" --query properties.configuration.ingress.fqdn -o tsv
```
Open the resulting HTTPS URL, check `/api/health` reports `azure`, register and upload. Verify Blob objects and Cosmos records in Azure Portal. Use Container Apps metrics and logs to observe replicas during tests. Cosmos database and container are created by the application on startup. Do not delete the resource group until coursework evidence is captured; to stop ongoing charges, delete your dedicated resource group when finished. Never delete a shared resource group.

## CI/CD
Push files to your own GitHub repository. The workflow tests each push and PR. After initial Azure deployment, configure repository variables ACR_NAME, AZURE_APP_NAME, AZURE_RESOURCE_GROUP and DEPLOY_ENABLED=true, and secret AZURE_CREDENTIALS (Azure service principal credentials scoped to required resources, with ACR build and Container Apps update permissions). Main-branch pushes then build an image and update the app. Prefer workload identity federation and managed identity for production. Deployment credentials are not included.

## Architecture and limitations
Browser -> Container Apps HTTP ingress -> stateless FastAPI replicas -> Cosmos DB metadata / private Blob Storage. Media delivery uses short-lived read-only SAS URLs, bypassing API bandwidth for media bytes. FFmpeg conversion and thumbnails currently happen synchronously during upload; a durable queue and independent worker are future improvements. The frontend is bundled with the API, so they scale together. Cosmos partitions by record kind; popular feeds may create hot partitions, so a sharded feed model is a future improvement. Offset pagination is suitable for small data only. No content moderation, password recovery, rate limiting, durable upload jobs or production-grade identity provider is included. Local SQLite mode is single-instance only. Cloud scaling is configured, not measured. No guarantee of free Azure operation. Review and understand the source, adapt it yourself and follow university AI use and attribution rules.
