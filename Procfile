web: python init_db.py && gunicorn 'app:create_app()' --bind 0.0.0.0:$PORT --workers 2 --threads 3 --timeout 60
