"""
manage.py — the app for command-line tasks, without loading any models.

    flask --app manage db upgrade                  apply migrations
    flask --app manage db migrate -m "message"     write a new migration
    flask --app manage <command> --help            the commands in phytoscan/cli.py
"""

from phytoscan.factory import create_app

app = create_app(overrides={"AUTO_MIGRATE": False}, load_models=False)
