## Run the Server 
Run the application with the bash command
PYTHONPATH=../database .venv/bin/uvicorn app.main:create_app --factory --reload
This enables it access the modules in ../database directory 