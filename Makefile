# Atalhos de desenvolvimento do ReqScriba
PYTHON ?= python3

.PHONY: install install-asr run test reindex user relatorio clean

install:
	$(PYTHON) -m pip install -r requirements-dev.txt

install-asr:
	$(PYTHON) -m pip install -r requirements-asr.txt

run:
	$(PYTHON) -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

test:
	$(PYTHON) -m pytest -q

reindex:
	$(PYTHON) -m app.workers.reindex

# Cria uma conta (a senha é pedida no terminal). Ex.: make user NOME="Ana Souza" EMAIL=ana@exemplo.com
user:
	$(PYTHON) -m app.workers.users --nome "$(NOME)" --email "$(EMAIL)"

# Relatório de uso do estudo de caso, anonimizado. Ex.: make relatorio EMAIL=ana@exemplo.com CODIGO=P1 [PROJETO=3]
relatorio:
	$(PYTHON) -m app.workers.relatorio_uso --email "$(EMAIL)" --codigo "$(CODIGO)" $(if $(PROJETO),--projeto $(PROJETO))

clean:
	rm -rf .pytest_cache **/__pycache__
