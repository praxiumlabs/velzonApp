
from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager    
from flask_migrate import Migrate
import os 

db = SQLAlchemy()
migrate = Migrate()  # Initialize Flask-Migrate

def create_app():
    app = Flask(__name__, template_folder='../templates')
    # Load from environment variables (use defaults only for non-sensitive dev things)
    app.config['SECRET_KEY'] = "wadawdg4ww"


    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///instance/db.sqlite'# Ensure correct file extension
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False


        # Check if secrets were loaded
    if not app.config['SECRET_KEY']:
         raise ValueError("No SECRET_KEY set for Flask application")
    if not app.config['SQLALCHEMY_DATABASE_URI']:
         raise ValueError("No DATABASE_URL set for Flask application")
    
    
    login_manager = LoginManager(app)
    login_manager.login_view = 'pages.login'

    db.init_app(app)
    migrate.init_app(app, db)  # Attach Flask-Migrate to the app and database

    from .models import User, Dashboard, Website  # Import models after initializing db

    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id)) 
    
    from .dashboards import dashboards
    from .apps import apps
    from .layouts import layouts    
    from .pages import pages

    app.register_blueprint(dashboards, url_prefix="/")
    app.register_blueprint(apps, url_prefix="/")
    app.register_blueprint(layouts, url_prefix="/")
    app.register_blueprint(pages, url_prefix="/")

    return app
