from flask_login import UserMixin
from . import db

# User Model
class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(100), unique=True)
    password = db.Column(db.String(100))
    username = db.Column(db.String(100), unique=True)
    websites = db.relationship('Website', backref='user', lazy=True) # Add this relationship

# Dashboard Model (already exists)
class Dashboard(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    service_id = db.Column(db.Integer)
    quota = db.Column(db.Integer)
    json_key = db.Column(db.String(100))
    note = db.Column(db.String(100))

# New Website Model
class Website(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)  # Link to the User model
    website_name = db.Column(db.String(100), nullable=False)
    website_url = db.Column(db.String(255), nullable=False)
    api_key = db.Column(db.Text, nullable=False)
    description = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=db.func.current_timestamp())
    indexing_api_key = db.Column(db.Text)  # Add this field for the Google Indexing API key

    def __repr__(self):
        return f"<Website {self.website_name}>"