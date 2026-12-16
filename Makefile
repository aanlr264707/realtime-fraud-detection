# Shortcuts. Run `make help` to list them.
.DEFAULT_GOAL := help
PYTHON ?= python3

.PHONY: help install train test api worker detector replay alerts-api demo dashboard skimmers demo-data up down

help:  ## Show this list
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-12s %s\n", $$1, $$2}'

install:  ## Install Python and Node dependencies
	cd fraud_engine && $(PYTHON) -m pip install -r requirements-dev.txt
	cd alerts-api && npm install
	cd dashboard && npm install

train:  ## Simulate data, train the model, write models/ and reports/
	cd fraud_engine && $(PYTHON) -m fraud_engine.train

test:  ## Run all unit tests
	cd fraud_engine && $(PYTHON) -m pytest
	cd alerts-api && npm test
	cd dashboard && npm test

api:  ## Run the scoring API on http://localhost:8000/docs
	cd fraud_engine && $(PYTHON) -m uvicorn fraud_engine.api:app --port 8000

worker:  ## Run a stream worker (needs Kafka and MongoDB)
	cd fraud_engine && $(PYTHON) -m fraud_engine.stream.worker

detector:  ## Run the skimmer detector (needs Kafka and MongoDB)
	cd fraud_engine && $(PYTHON) -m fraud_engine.stream.detector

replay:  ## Send simulated transactions and chargebacks to Kafka
	cd fraud_engine && $(PYTHON) -m fraud_engine.stream.replay --rate 100 --with-feedback

alerts-api:  ## Run the Node.js alerts API on http://localhost:3000
	cd alerts-api && npm run dev

demo:  ## Alerts API in demo mode: real pipeline output, live feed, no Kafka/MongoDB
	cd alerts-api && npm run demo

dashboard:  ## Run the dashboard on http://localhost:5173 (start `make demo` first)
	cd dashboard && npm run dev

skimmers:  ## Replay the simulation through the skimmer detector, write reports/compromise.json
	cd fraud_engine && $(PYTHON) -m fraud_engine.compromise

demo-data:  ## Rebuild the demo data from the pipeline (after retraining)
	cd fraud_engine && $(PYTHON) -m fraud_engine.demo_data

up:  ## Run everything in Docker
	docker compose up --build

down:  ## Stop the Docker stack
	docker compose down
