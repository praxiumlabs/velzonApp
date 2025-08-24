



from flask import Blueprint, render_template, request, jsonify, redirect, url_for, flash, send_from_directory
from flask_login import login_required, current_user
from .models import Website, db
from urllib.parse import urlparse
import requests
from bs4 import BeautifulSoup
import csv
import os
from datetime import datetime
import shutil
import json
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from .models import Dashboard

apps = Blueprint('apps', __name__, template_folder='templates', static_folder='static')

def extract_domain(url):
    """Extracts the domain (with scheme and trailing slash) from a URL."""
    parsed_url = urlparse(url)
    return f"{parsed_url.scheme}://{parsed_url.netloc}/"

def get_website_for_domain(domain):
    """Retrieves a Website object based on the domain and current user."""
    return Website.query.filter_by(user_id=current_user.id, website_url=domain).first()

def get_wordpress_content(url, website_url):
    """Fetches title, headers, and description from a WordPress page."""
    website = Website.query.filter_by(user_id=current_user.id, website_url=extract_domain(website_url)).first()
    if not website:
        raise ValueError(f"No matching website found for URL: {website_url}")

    api_endpoint = website.website_url
    auth_credentials = f"Bearer {website.api_key}"
    slug = urlparse(url).path.split('/')[-2]
    headers = {'Authorization': auth_credentials}
    params = {'slug': slug, '_fields': 'id,title,content,yoast_head'}

    try:
        response = requests.get(f"{api_endpoint}/wp-json/wp/v2/posts", headers=headers, params=params)
        response.raise_for_status()
        post_data = response.json()
        if post_data:
            return post_data[0]
        return None
    except requests.exceptions.RequestException as e:
        print(f"Error fetching content from {url}: {e}")
        return None

def update_wordpress_content(url, data, website_url):
    """Updates content of a WordPress post using its REST API."""
    website = Website.query.filter_by(user_id=current_user.id, website_url=extract_domain(website_url)).first()
    if not website:
        raise ValueError(f"No matching website found for URL: {website_url}")

    api_endpoint = website.website_url
    auth_credentials = f"Bearer {website.api_key}"
    post_id = data.get('id')
    if not post_id:
        raise ValueError("Post ID is required for updating content.")

    headers = {'Content-Type': 'application/json', 'Authorization': auth_credentials}
    api_url = f"{api_endpoint}/wp-json/wp/v2/posts/{post_id}"

    try:
        response = requests.put(api_url, headers=headers, json=data)
        response.raise_for_status()
        return True
    except requests.exceptions.RequestException as e:
        print(f"Error updating content for {url}: {e}")
        return False

@apps.route('/apps/single-page-editor')
@login_required
def single_page_editor():
    websites = Website.query.filter_by(user_id=current_user.id).all()
    return render_template('dashboards/single-page-editor.html', websites=websites)

@apps.route('/fetch-content', methods=['POST'])
@login_required
def fetch_content():
    data = request.get_json()
    url = data.get('url')
    website_url = data.get('website_url')
    if not website_url:
        return jsonify({'error': 'Website URL is required'}), 400
    try:
        post_data = get_wordpress_content(url, website_url)
        if post_data:
            title = post_data['title']['rendered']
            content = post_data['content']['rendered']
            yoast_head = post_data.get('yoast_head', '')
            soup_head = BeautifulSoup(yoast_head, 'html.parser')
            description_tag = soup_head.find('meta', property='og:description')
            description = description_tag.get('content') if description_tag else ""

            headers = {}
            soup = BeautifulSoup(content, 'html.parser')
            for tag in ['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p']:
                elements = soup.find_all(tag)
                for i, el in enumerate(elements):
                    headers[f'{tag}_{i + 1}'] = el.text.strip()
            images = soup.find_all('img')
            for i, img in enumerate(images):
                alt_text = img.get('alt', '')
                headers[f'img_{i + 1}_alt'] = alt_text

            return jsonify({'title': title, 'headers': headers, 'description': description})
        else:
            return jsonify({'error': 'Content not found'}), 404
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        print(f"Error in fetch_content: {e}")
        return jsonify({'error': 'Failed to fetch content'}), 500

@apps.route('/update-content', methods=['POST'])
@login_required
def update_content():
    data = request.get_json()
    url = data.get('url')
    website_url = data.get('website_url')
    title = data.get('title')
    description = data.get('description')
    headers = data.get('headers', {})

    if not website_url:
        return jsonify({'error': 'Website URL is required'}), 400

    try:
        post_data = get_wordpress_content(url, website_url)
        if not post_data:
            return jsonify({'error': 'Content not found'}), 404

        soup = BeautifulSoup(post_data['content']['rendered'], 'html.parser')
        soup_head = BeautifulSoup(post_data.get('yoast_head', ''), 'html.parser')

        if title:
            title_tag = soup_head.find('title')
            if title_tag:
                title_tag.string = title
            else:
                new_title_tag = soup_head.new_tag('title')
                new_title_tag.string = title
                soup_head.head.append(new_title_tag)

        if description:
            description_tag = soup_head.find('meta', property='og:description')
            if description_tag:
                description_tag['content'] = description
            else:
                new_description_tag = soup_head.new_tag('meta', property='og:description', content=description)
                soup_head.head.append(new_description_tag)

        updated_content_soup = BeautifulSoup(post_data['content']['rendered'], 'html.parser')
        for key, value in headers.items():
            parts = key.split('_')
            tag_name = parts[0]
            index = int(parts[1]) if len(parts) > 1 else 1
            elements = updated_content_soup.find_all(tag_name)
            if len(elements) >= index:
                elements[index - 1].string = value

        payload = {
            'id': post_data['id'],
            'title': title,
            'content': str(updated_content_soup),
            'yoast_head_json': {
                'title': title,
                'og_description': description,
                'twitter_description': description,
                # Add other relevant Yoast SEO fields if needed
            }
        }

        if update_wordpress_content(url, payload, website_url):
            return jsonify({'message': 'Content updated successfully'})
        else:
            return jsonify({'error': 'Failed to update content'}), 500

    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        print(f"Error in update_content: {e}")
        return jsonify({'error': 'Failed to update content'}), 500

# Manage Websites Routes (No significant changes needed for the core functionality)
@apps.route('/apps/manage-websites')
@login_required
def manage_websites():
    websites = Website.query.filter_by(user_id=current_user.id).all()
    return render_template('dashboards/manage-websites.html', websites=websites)

@apps.route('/apps/add-website', methods=['POST'])
@login_required
def add_website():
    website_name = request.form.get('website_name')
    website_url = request.form.get('website_url')
    api_key = request.form.get('api_key')
    description = request.form.get('description')

    if not website_name or not website_url or not api_key:
        flash('Website Name, URL, and API Key are required.', 'error')
        return redirect(url_for('apps.manage_websites'))

    # Normalize website URL to ensure consistency
    normalized_url = extract_domain(website_url)

    new_website = Website(
        user_id=current_user.id,
        website_name=website_name,
        website_url=normalized_url,
        api_key=api_key,
        description=description
    )
    db.session.add(new_website)
    db.session.commit()
    flash(f'Website "{website_name}" added successfully.', 'success')
    return redirect(url_for('apps.manage_websites'))

@apps.route('/apps/delete-website/<int:website_id>', methods=['POST'])
@login_required
def delete_website(website_id):
    website = Website.query.filter_by(id=website_id, user_id=current_user.id).first()
    if website:
        db.session.delete(website)
        db.session.commit()
        return jsonify({'success': True, 'message': 'Website deleted successfully'})
    return jsonify({'success': False, 'message': 'Website not found'})


def clear_user_uploads_folder(user_folder_path):
    if os.path.exists(user_folder_path):
        for filename in os.listdir(user_folder_path):
            file_path = os.path.join(user_folder_path, filename)
            try:
                if os.path.isfile(file_path) or os.path.islink(file_path):
                    os.unlink(file_path)
                elif os.path.isdir(file_path):
                    shutil.rmtree(file_path)
            except Exception as e:
                print(f'Failed to delete {file_path}. Reason: {e}')

@apps.route('/upload-csv', methods=['GET', 'POST'])
@login_required
def upload_csv():
    if request.method == 'POST':
        if 'csv_file' not in request.files:
            flash('No file part', 'error')
            return redirect(request.url)
        file = request.files['csv_file']
        if file.filename == '':
            flash('No selected file', 'error')
            return redirect(request.url)
        if file and file.filename.endswith('.csv'):
            user_id = current_user.id
            user_folder = os.path.join(apps.root_path, 'uploads', str(user_id))
            clear_user_uploads_folder(user_folder)
            os.makedirs(user_folder, exist_ok=True)
            timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
            secure_filename = f'edited_bulk_editor_data_{timestamp}.csv'
            csv_filepath = os.path.join(user_folder, secure_filename)
            file.save(csv_filepath)
            return redirect(url_for('apps.process_uploaded_csv', filename=secure_filename))
        flash('Invalid file type. Only CSV files are allowed.', 'error')
        return redirect(request.url)
    return render_template('dashboards/upload_csv.html')

def read_csv_to_dict(filepath):
    with open(filepath, 'r', newline='', encoding='utf-8') as csvfile:
        reader = csv.DictReader(csvfile)
        return list(reader)

@apps.route('/process-uploaded-csv/<filename>', methods=['GET', 'POST'])
@login_required
def process_uploaded_csv(filename):
    user_id = current_user.id
    csv_filepath = os.path.join(apps.root_path, 'uploads', str(user_id), filename)

    try:
        csv_data = read_csv_to_dict(csv_filepath)
    except FileNotFoundError:
        flash('CSV file not found.', 'error')
        return redirect(url_for('apps.upload_csv'))
    except Exception as e:
        flash(f'Error reading CSV: {e}', 'error')
        return redirect(url_for('apps.upload_csv'))

    if request.method == 'POST':
        for row in csv_data:
            url = row.get('URL')
            new_title = row.get('Title')
            new_description = row.get('Description')
            if not url:
                flash('URL is missing in a row.', 'error')
                continue
            try:
                website_url_from_csv = row.get('Website URL')
                if not website_url_from_csv:
                    flash(f'Website URL is missing for URL: {url}', 'error')
                    continue

                post_data = get_wordpress_content(url, website_url_from_csv)
                if not post_data:
                    flash(f'Failed to find post for URL: {url} on {website_url_from_csv}.', 'error')
                    continue

                post_id = post_data['id']
                content = post_data['content']['rendered']
                yoast_head = post_data.get('yoast_head', '')
                soup = BeautifulSoup(content, 'html.parser')
                soup_head = BeautifulSoup(yoast_head, 'html.parser')

                if new_title:
                    title_tag = soup_head.find('title')
                    if title_tag:
                        title_tag.string = new_title
                    else:
                        new_title_tag = soup_head.new_tag('title')
                        new_title_tag.string = new_title
                        soup_head.head.append(new_title_tag)

                if new_description:
                    description_tag = soup_head.find('meta', property='og:description')
                    if description_tag:
                        description_tag['content'] = new_description
                    else:
                        new_description_tag = soup_head.new_tag('meta', property='og:description', content=new_description)
                        soup_head.head.append(new_description_tag)

                updated_content_soup = BeautifulSoup(post_data['content']['rendered'], 'html.parser')
                # You would need logic here to update content based on other columns in your CSV
                # For example, if you have columns like 'h1_1', 'p_1', etc.

                payload = {
                    'id': post_id,
                    'title': new_title,
                    'content': str(updated_content_soup),
                    'yoast_head_json': {
                        'title': new_title,
                        'og_description': new_description,
                        'twitter_description': new_description,
                        # Add other relevant Yoast SEO fields if needed
                    }
                }

                if update_wordpress_content(url, payload, website_url_from_csv):
                    flash(f'Content updated successfully for URL: {url} on {website_url_from_csv}', 'success')
                else:
                    flash(f'Failed to update content for URL: {url} on {website_url_from_csv}', 'error')

            except ValueError as e:
                flash(str(e), 'error')
            except Exception as e:
                flash(f'Error processing URL {url}: {e}', 'error')

        flash('Bulk updates processed.', 'info')
        return render_template('dashboards/process-csv.html')

    return render_template('dashboards/process-csv.html')

@apps.route('/fetch-contents', methods=['POST'])
@login_required
def fetch_contents():
    data = request.json
    urls = data.get('urls', [])
    website_url = data.get('website_url') # Expecting website_url for context
    if not website_url:
        return jsonify({'error': 'Website URL is required'}), 400
    all_content = {}
    for url in urls:
        try:
            post_data = get_wordpress_content(url, website_url)
            if post_data:
                title = post_data['title']['rendered']
                content = post_data['content']['rendered']
                yoast_head = post_data.get('yoast_head', '')
                soup = BeautifulSoup(content, 'html.parser')
                soup_head = BeautifulSoup(yoast_head, 'html.parser')

                description_tag = soup_head.find('meta', property='og:description')
                description = description_tag.get('content') if description_tag else ""

                headers = {}
                for tag in ['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p']:
                    elements = soup.find_all(tag)
                    for i, el in enumerate(elements):
                        headers[f'{tag}_{i + 1}'] = el.text.strip()
                images = soup.find_all('img')
                for i, img in enumerate(images):
                    alt_text = img.get('alt', '')
                    headers[f'img_{i + 1}_alt'] = alt_text

                all_content[url] = {'title': title, 'headers': headers, 'description': description}
            else:
                all_content[url] = {'error': 'Content not found'}
        except ValueError as e:
            all_content[url] = {'error': str(e)}
        except Exception as e:
            all_content[url] = {'error': str(e)}
    return jsonify(all_content)

@apps.route('/static/<path:filename>', methods=['GET'])
def serve_static(filename):
    return send_from_directory(apps.static_folder, filename)























# Google Indexing Starts

from flask import Blueprint, render_template, request, jsonify, flash, redirect, url_for
from flask_login import login_required, current_user
from .models import Website, db
from google.oauth2 import service_account
from googleapiclient.discovery import build
import json



@apps.route('/apps/api-index')
@login_required
def api_index_page():
    websites = Website.query.filter_by(user_id=current_user.id).all()
    return render_template('dashboards/api-index.html', websites=websites)

@apps.route('/apps/api-index-settings')
@login_required
def api_index_settings_page():
    websites = Website.query.filter_by(user_id=current_user.id).all()
    return render_template('dashboards/api-index-settings.html', websites=websites, settings_message=None, settings_success=None)

@apps.route('/apps/api-index-settings', methods=['POST'])
@login_required
def save_indexing_settings():
    websites = Website.query.filter_by(user_id=current_user.id).all()
    settings_message = None
    settings_success = False
    for website in websites:
        key_name = f"service_account_key_{website.id}"
        api_key_content = request.form.get(key_name)
        website.indexing_api_key = api_key_content
    db.session.commit()
    settings_message = "Indexing API settings saved successfully."
    settings_success = True
    return render_template('dashboards/api-index-settings.html', websites=websites, settings_message=settings_message, settings_success=settings_success)

def get_indexing_service(service_account_key_json):
    """Builds and returns the Google Indexing API service object."""
    try:
        creds = service_account.Credentials.from_service_account_info(json.loads(service_account_key_json), scopes=['https://www.googleapis.com/auth/indexing'])
        service = build('indexing', 'v3', credentials=creds)
        return service
    except Exception as e:
        print(f"Error creating indexing service: {e}")
        return None

@apps.route('/api/index/submit', methods=['POST'])
@login_required
def submit_indexing_request():
    data = request.get_json()
    website_id = data.get('website_id')
    url = data.get('url')
    action = data.get('action')

    if not website_id or not url or not action:
        return jsonify({'error': 'Website ID, URL, and Action are required'}), 400

    website = Website.query.get(website_id)
    if not website:
        return jsonify({'error': 'Website not found'}), 404

    if not website.indexing_api_key:
        return jsonify({'error': f'Indexing API key not configured for {website.website_name}'}), 400

    service = get_indexing_service(website.indexing_api_key)
    if not service:
        return jsonify({'error': 'Failed to initialize Google Indexing API service'}), 500

    try:
        if action == 'URL_UPDATED':
            request_body = {'url': url, 'type': 'URL_UPDATED'}
            response = service.urlNotifications().publish(body=request_body).execute()
            return jsonify({'message': f'Successfully submitted "{url}" for indexing. Response: {response}'})
        elif action == 'URL_DELETED':
            request_body = {'url': url, 'type': 'URL_DELETED'}
            response = service.urlNotifications().publish(body=request_body).execute()
            return jsonify({'message': f'Successfully submitted "{url}" for removal. Response: {response}'})
        else:
            return jsonify({'error': f'Invalid action: {action}'}), 400
    except Exception as e:
        print(f"Error submitting indexing request for {url}: {e}")
        return jsonify({'error': f'Failed to submit indexing request for "{url}": {e}'}), 500

@apps.route('/apps/api-index/bulk')
@login_required
def api_bulk_index_page():
    websites = Website.query.filter_by(user_id=current_user.id).all()
    return render_template('dashboards/api-index-bulk.html', websites=websites) # Create this template

def get_indexing_service(service_account_key_json):
    """Builds and returns the Google Indexing API service object."""
    try:
        creds = service_account.Credentials.from_service_account_info(json.loads(service_account_key_json), scopes=['https://www.googleapis.com/auth/indexing'])
        service = build('indexing', 'v3', credentials=creds)
        return service
    except Exception as e:
        print(f"Error creating indexing service: {e}")
        return None

def callback(request_id, response, exception):
    """Callback function for batch requests."""
    if exception:
        print (f"Error for {request_id}: {exception}")
    else:
        print (f"Response for {request_id}: {response}")

@apps.route('/api/index/submit/bulk', methods=['POST'])
@login_required
def submit_bulk_indexing_request():
    data = request.get_json()
    website_id = data.get('website_id')
    urls = data.get('urls')
    action = data.get('action')

    if not website_id or not urls or not action:
        return jsonify({'error': 'Website ID, URLs, and Action are required'}), 400

    website = Website.query.get(website_id)
    if not website:
        return jsonify({'error': 'Website not found'}), 404

    if not website.indexing_api_key:
        return jsonify({'error': f'Indexing API key not configured for {website.website_name}'}), 400

    service = get_indexing_service(website.indexing_api_key)
    if not service:
        return jsonify({'error': 'Failed to initialize Google Indexing API service'}), 500

    batch = service.new_batch_http_request(callback=callback)
    success_count = 0
    errors = []

    for url in urls:
        body = {'url': url, 'type': action}
        try:
            batch.add(service.urlNotifications().publish(body=body))
            success_count += 1
        except Exception as e:
            errors.append(f"Error adding {url} to batch: {e}")

    try:
        batch.execute()
        return jsonify({'message': f'Successfully submitted {success_count} URLs in batch.', 'errors': errors, 'success_count': success_count})
    except Exception as e:
        print(f"Error executing batch request: {e}")
        return jsonify({'error': f'Failed to execute batch request: {e}', 'errors': errors}), 500








# BULK EDITORRR


# velzon/apps.py (or your relevant application file)

import os
import csv
import json
import shutil
import traceback
from datetime import datetime
from threading import Thread
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from flask import (Blueprint, Flask, current_app, flash, jsonify,
                   redirect, render_template, request, send_from_directory,
                   url_for)
# Assuming Flask-Login is set up for current_user and login_required
from flask_login import current_user, login_required
# Assuming .models contains your Website model and db object
from .models import Website, db
from werkzeug.utils import secure_filename

# --- Blueprint Definition ---
# If using blueprints, define it here. Otherwise, remove 'apps.' prefix from routes
# and use @app.route decorator directly in your main app file.
apps = Blueprint('apps', __name__, template_folder='templates')

# --- Configuration ---

# Define maximum number of tags to include in CSV columns
# *** ADJUST THESE based on your expected content structure ***
MAX_H1_TAGS = 5
MAX_H2_TAGS = 15
MAX_P_TAGS = 50

# --- Upload Configuration ---
# Define UPLOAD_FOLDER correctly relative to your app's instance or root path
UPLOAD_FOLDER = os.path.join(os.getcwd(), 'uploads') # Example: 'uploads' in project root
ALLOWED_EXTENSIONS = {'csv'}
MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 16 MB limit

# Ensure the upload folder exists
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# Dictionary to store the status of bulk updates (In-memory store, will be lost on app restart)
bulk_edit_sessions = {}

# --- Helper Functions ---

def allowed_file(filename):
    """Checks if the uploaded file extension is allowed."""
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def extract_domain(url):
    """Extracts the domain (with scheme and trailing slash) from a URL."""
    try:
        parsed_url = urlparse(url)
        if not parsed_url.scheme or not parsed_url.netloc: return None
        return f"{parsed_url.scheme}://{parsed_url.netloc}/"
    except Exception: return None

# --- WordPress Interaction Functions ---

def get_wordpress_content(url, website_url_base, user_id):
    """
    Fetches post/page data from WordPress REST API using slug.
    Tries both 'posts' and 'pages' endpoints.
    Uses explicitly passed user_id for database query.
    """
    if not user_id:
        raise ValueError("user_id was not provided to get_wordpress_content.")

    # Query using the passed user_id
    website = Website.query.filter_by(user_id=user_id, website_url=website_url_base).first()
    if not website:
        raise ValueError(f"No matching website config found for base URL: {website_url_base} and user ID: {user_id}")

    api_endpoint = website.website_url
    auth_credentials = f"Bearer {website.api_key}"

    parsed_url = urlparse(url)
    path_parts = [part for part in parsed_url.path.split('/') if part]
    if not path_parts:
        raise ValueError(f"Invalid URL path: {url}")
    slug = path_parts[-1]

    print(f"Attempting to fetch WP content with slug: '{slug}' from base: {api_endpoint} (User ID: {user_id})")

    headers = {'Authorization': auth_credentials}
    params = {
        'slug': slug,
        '_fields': 'id,title,content,excerpt,meta,yoast_head_json,slug',
        'context': 'view'
    }

    content_data = None
    endpoints_to_try = ['posts', 'pages']

    for endpoint_type in endpoints_to_try:
        api_url_fetch = f"{api_endpoint}/wp-json/wp/v2/{endpoint_type}"
        try:
            response = requests.get(api_url_fetch, headers=headers, params=params, timeout=20)
            print(f" - Trying {endpoint_type}: {response.url} -> Status: {response.status_code}")

            if response.status_code == 200:
                post_data_list = response.json()
                if post_data_list:
                    content_data = post_data_list[0]
                    print(f" - Found content via '{endpoint_type}' endpoint.")
                    break
            elif response.status_code == 401 or response.status_code == 403:
                 print(f" - Auth Error ({response.status_code}) fetching from {endpoint_type}. Check API Key permissions.")
            # Continue on 404 or other errors

        except requests.exceptions.Timeout:
             print(f"!! Timeout error fetching from {api_url_fetch}")
             continue
        except requests.exceptions.RequestException as e:
            print(f"!! Error fetching content from {api_url_fetch}: {e}")
            continue

    if not content_data:
         print(f" - No content found for slug '{slug}' after checking {endpoints_to_try}.")
         return None

    return content_data


def update_wordpress_content_by_id(post_id, data, website):
    """Updates content of a WordPress post using its ID and REST API."""
    if not website:
         print("Error: Website object is None in update_wordpress_content_by_id")
         raise ValueError("Website configuration is missing.")
    if not post_id:
        raise ValueError("Post ID is required for updating content.")

    api_endpoint = website.website_url
    auth_credentials = f"Bearer {website.api_key}"
    headers = {'Content-Type': 'application/json', 'Authorization': auth_credentials}
    api_url = f"{api_endpoint}/wp-json/wp/v2/posts/{post_id}" # Default to posts

    try:
        response = requests.post(api_url, headers=headers, json=data, timeout=30)
        print(f"Update Request URL: {api_url} (Post ID: {post_id})")
        print(f"Update Payload Keys: {list(data.keys())}")
        print(f"Update Response Status: {response.status_code}")

        if response.status_code == 404:
             print(f" - Update failed on /posts endpoint ({response.status_code}), trying /pages...")
             api_url = f"{api_endpoint}/wp-json/wp/v2/pages/{post_id}"
             response = requests.post(api_url, headers=headers, json=data, timeout=30)
             print(f"Update Request URL (Pages): {api_url}")
             print(f"Update Response Status (Pages): {response.status_code}")

        response.raise_for_status()
        print(f" - Update successful for Post ID: {post_id}")
        return True

    except requests.exceptions.Timeout:
        print(f"!! Timeout error updating Post ID {post_id}")
        return False
    except requests.exceptions.RequestException as e:
        print(f"!! Error updating content for Post ID {post_id}: {e}")
        if hasattr(e, 'response') and e.response is not None:
            print(f"Response Status: {e.response.status_code}")
            print(f"Response Text: {e.response.text}")
        return False
    except Exception as e:
        print(f"!! Unexpected error during update for Post ID {post_id}: {e}")
        traceback.print_exc()
        return False


# --- Bulk Editor Routes ---

@apps.route('/bulk-page-editor', methods=['GET', 'POST'])
@login_required
def bulk_page_editor():
    """Handles the initial form submission for bulk editing and generates the CSV."""
    # === GET Request ===
    if request.method == 'GET':
        websites = Website.query.filter_by(user_id=current_user.id).all()
        return render_template('dashboards/bulk-page-editor.html', websites=websites)

    # === POST Request ===
    selected_website_id = request.form.get('website_id')
    urls_text = request.form.get('urls')
    websites = Website.query.filter_by(user_id=current_user.id).all() # Fetch again for error case

    if not selected_website_id or not urls_text:
        flash("Please select a website and provide URLs.", 'error')
        return render_template('dashboards/bulk-page-editor.html', websites=websites)

    selected_website = Website.query.get(selected_website_id)
    if not selected_website or selected_website.user_id != current_user.id:
        flash("Selected website not found or not authorized.", 'error')
        return render_template('dashboards/bulk-page-editor.html', websites=websites)

    website_base_url = selected_website.website_url
    urls = [url.strip() for url in urls_text.splitlines() if url.strip()]
    valid_urls = []
    skipped_urls = []

    for url in urls:
        domain = extract_domain(url)
        if domain and domain == website_base_url:
            valid_urls.append(url)
        else:
            skipped_urls.append(url)
            flash(f"URL '{url}' does not belong to the selected website '{selected_website.website_name}' or is invalid, and will be skipped.", 'warning')

    if not valid_urls:
        flash("No valid URLs provided for the selected website.", 'error')
        return render_template('dashboards/bulk-page-editor.html', websites=websites)

    user_id = current_user.id
    session_id = f"{user_id}_{datetime.now().strftime('%Y%m%d%H%M%S%f')}"
    bulk_edit_sessions[session_id] = {
        'website_id': selected_website_id,
        'website_url': website_base_url,
        'website_name': selected_website.website_name,
        'user_id': user_id, # Store user_id for later verification
        'urls': valid_urls,
        'status': {url: {'status': 'pending', 'timestamp': None, 'error': None, 'info': None} for url in valid_urls}
    }

    fieldnames = ['URL', 'ID', 'Title', 'Meta Description']
    fieldnames.extend([f'H1_{i+1}' for i in range(MAX_H1_TAGS)])
    fieldnames.extend([f'H2_{i+1}' for i in range(MAX_H2_TAGS)])
    fieldnames.extend([f'P_{i+1}' for i in range(MAX_P_TAGS)])
    fieldnames.append('Slug')

    csv_filename = f"bulk_edit_{session_id}.csv"
    user_folder = os.path.join(UPLOAD_FOLDER, str(user_id))
    os.makedirs(user_folder, exist_ok=True)
    csv_filepath = os.path.join(user_folder, csv_filename)

    # --- Generate CSV ---
    try:
        with open(csv_filepath, 'w', newline='', encoding='utf-8') as csvfile:
            writer = csv.DictWriter(csvfile, fieldnames=fieldnames, extrasaction='ignore')
            writer.writeheader()

            processed_count = 0
            total_urls = len(valid_urls)
            print(f"\n--- Starting CSV Generation (Session: {session_id}) ---")
            # Flashing here might be less useful as user is redirected quickly
            # flash(f"Generating CSV for {total_urls} URLs... This may take a moment.", "info")

            for url in valid_urls:
                processed_count += 1
                print(f"Processing URL {processed_count}/{total_urls}: {url}")
                row_data = {'URL': url}
                try:
                    # Call get_wordpress_content with user_id
                    post_data = get_wordpress_content(url, website_base_url, user_id) # Pass user_id

                    if post_data:
                        post_id = post_data.get('id')
                        title = post_data.get('title', {}).get('rendered', '')
                        slug = post_data.get('slug', '')
                        meta_description = ''
                        yoast_json = post_data.get('yoast_head_json', {})
                        if yoast_json and 'description' in yoast_json:
                            meta_description = yoast_json['description']
                        elif 'excerpt' in post_data and post_data['excerpt'].get('rendered'):
                            excerpt_soup = BeautifulSoup(post_data['excerpt']['rendered'], 'html.parser')
                            meta_description = excerpt_soup.get_text(strip=True)

                        row_data['ID'] = post_id
                        row_data['Title'] = title
                        row_data['Meta Description'] = meta_description
                        row_data['Slug'] = slug

                        html_content = post_data.get('content', {}).get('rendered', '')
                        if html_content:
                            soup = BeautifulSoup(html_content, 'html.parser')
                            h1_tags = soup.find_all('h1')
                            h2_tags = soup.find_all('h2')
                            p_tags = soup.find_all('p')
                            for i in range(MAX_H1_TAGS): row_data[f'H1_{i+1}'] = h1_tags[i].get_text(strip=True) if i < len(h1_tags) else ''
                            for i in range(MAX_H2_TAGS): row_data[f'H2_{i+1}'] = h2_tags[i].get_text(strip=True) if i < len(h2_tags) else ''
                            for i in range(MAX_P_TAGS): row_data[f'P_{i+1}'] = p_tags[i].get_text(strip=True) if i < len(p_tags) else ''
                        else:
                            print(f" - Content block is empty for {url}")
                            for i in range(MAX_H1_TAGS): row_data[f'H1_{i+1}'] = ''
                            for i in range(MAX_H2_TAGS): row_data[f'H2_{i+1}'] = ''
                            for i in range(MAX_P_TAGS): row_data[f'P_{i+1}'] = ''
                    else:
                        print(f" - Failed to retrieve content for {url}")
                        row_data['ID'] = 'FETCH_ERROR'
                        row_data['Title'] = 'ERROR: Content not found or fetch failed'
                    writer.writerow(row_data)
                except Exception as e:
                    print(f"!! Error processing URL {url} for CSV: {e}")
                    # Don't print traceback here usually, just log the error for the row
                    error_row = {'URL': url, 'ID': 'PARSE_ERROR', 'Title': f'Error fetching/parsing: {e}'}
                    writer.writerow(error_row)
            print(f"--- Finished CSV Generation (Session: {session_id}) ---")
        # Redirect to download/upload page
        return render_template('dashboards/bulk_edit_download.html',
                               csv_filename=csv_filename, session_id=session_id,
                               website_name=selected_website.website_name,
                               num_urls=len(valid_urls), num_skipped=len(skipped_urls))
    except Exception as e:
        # Catch any broader errors during file writing or setup
        print(f"!! Unexpected error during CSV generation setup or file write: {e}")
        traceback.print_exc() # Print traceback for unexpected errors
        flash(f"An unexpected error occurred during CSV generation: {e}", "error")
        # Redirect back to the form page on error
        return redirect(url_for('apps.bulk_page_editor'))


@apps.route('/bulk-edit/download/<session_id>/<filename>')
@login_required
def download_bulk_edit_csv(session_id, filename):
    """Serves the generated CSV file for download."""
    user_id = current_user.id
    user_folder = os.path.join(UPLOAD_FOLDER, str(user_id))
    filepath = os.path.join(user_folder, filename)

    if not filename.startswith(f"bulk_edit_{session_id}") or not os.path.exists(filepath):
        flash("CSV file not found or access denied.", 'error')
        return redirect(url_for('apps.bulk_page_editor'))

    # Security Check: Ensure user requesting download owns the session
    session_user_id = bulk_edit_sessions.get(session_id, {}).get('user_id')
    if not session_user_id or session_user_id != user_id:
        flash("Session mismatch or access denied.", 'error')
        return redirect(url_for('apps.bulk_page_editor'))

    try:
        return send_from_directory(user_folder, filename, as_attachment=True)
    except Exception as e:
        print(f"Error serving file {filename} for session {session_id}: {e}")
        flash("Could not download the file.", "error")
        return redirect(url_for('apps.bulk_page_editor'))


@apps.route('/bulk-edit/upload/<session_id>', methods=['POST'])
@login_required
def upload_edited_bulk_csv(session_id):
    """Handles the upload of the edited CSV file and starts the background processing."""
    if session_id not in bulk_edit_sessions:
        flash("Invalid or expired bulk edit session.", 'error')
        return redirect(url_for('apps.bulk_page_editor'))

    # Security Check: Ensure user uploading owns the session
    session_user_id = bulk_edit_sessions[session_id].get('user_id')
    if not session_user_id or session_user_id != current_user.id:
         flash("Session mismatch or access denied.", 'error')
         return redirect(url_for('apps.bulk_page_editor'))

    if 'edited_csv_file' not in request.files:
        flash('No file part in the request.', 'error')
        # Redirect back to the download/upload page
        csv_filename = f"bulk_edit_{session_id}.csv"
        website_name = bulk_edit_sessions[session_id].get('website_name', 'Selected Website')
        num_urls = len(bulk_edit_sessions[session_id].get('urls', []))
        return render_template('dashboards/bulk_edit_download.html',
                               csv_filename=csv_filename, session_id=session_id,
                               website_name=website_name, num_urls=num_urls)

    file = request.files['edited_csv_file']
    if file.filename == '':
        flash('No file selected for upload.', 'warning')
        csv_filename = f"bulk_edit_{session_id}.csv"
        website_name = bulk_edit_sessions[session_id].get('website_name', 'Selected Website')
        num_urls = len(bulk_edit_sessions[session_id].get('urls', []))
        return render_template('dashboards/bulk_edit_download.html',
                               csv_filename=csv_filename, session_id=session_id,
                               website_name=website_name, num_urls=num_urls)

    if file and allowed_file(file.filename):
        user_id = current_user.id # Get user_id for saving file and passing to thread
        original_filename = secure_filename(file.filename)
        upload_filename = f"uploaded_{session_id}_{original_filename}"
        user_folder = os.path.join(UPLOAD_FOLDER, str(user_id))
        os.makedirs(user_folder, exist_ok=True)
        filepath = os.path.join(user_folder, upload_filename)

        try:
            file.save(filepath)
            print(f"Uploaded file saved to: {filepath}")

            # Start background processing thread, passing user_id
            thread = Thread(target=process_uploaded_bulk_csv,
                            args=(user_id, filepath, session_id, current_app._get_current_object()))
            thread.daemon = True
            thread.start()

            flash('File uploaded successfully! Processing started in the background.', 'info')
            return redirect(url_for('apps.bulk_edit_status', session_id=session_id))

        except Exception as e:
            print(f"Error saving uploaded file or starting thread: {e}")
            traceback.print_exc()
            flash(f"An error occurred during file upload: {e}", 'error')
            csv_filename = f"bulk_edit_{session_id}.csv"
            website_name = bulk_edit_sessions[session_id].get('website_name', 'Selected Website')
            num_urls = len(bulk_edit_sessions[session_id].get('urls', []))
            return render_template('dashboards/bulk_edit_download.html',
                                   csv_filename=csv_filename, session_id=session_id,
                                   website_name=website_name, num_urls=num_urls)
    else:
        flash('Invalid file type. Only CSV files (.csv) are allowed.', 'error')
        csv_filename = f"bulk_edit_{session_id}.csv"
        website_name = bulk_edit_sessions[session_id].get('website_name', 'Selected Website')
        num_urls = len(bulk_edit_sessions[session_id].get('urls', []))
        return render_template('dashboards/bulk_edit_download.html',
                               csv_filename=csv_filename, session_id=session_id,
                               website_name=website_name, num_urls=num_urls)


def process_uploaded_bulk_csv(user_id, csv_filepath, session_id, app):
    """
    Processes the uploaded CSV in a background thread.
    Accepts user_id explicitly. Includes full traceback logging on errors.
    """
    print(f"\n--- Starting Background Bulk Update Process (Session: {session_id}, User: {user_id}) ---")
    start_time = datetime.now()

    with app.app_context():
        if session_id not in bulk_edit_sessions:
            print(f"Error: Session {session_id} not found at start of processing thread.")
            return

        session_data = bulk_edit_sessions[session_id]
        website_id = session_data['website_id']
        website_base_url = session_data['website_url']
        urls_in_session = list(session_data['status'].keys())

        website = Website.query.get(website_id)
        if not website:
            print(f"Error: Website with ID {website_id} not found in database.")
            for url in urls_in_session:
                if session_data['status'][url]['status'] == 'pending':
                    session_data['status'][url]['status'] = 'failed'
                    session_data['status'][url]['error'] = 'Website config missing in DB'
                    session_data['status'][url]['timestamp'] = datetime.now().isoformat()
            return

        # Verify session user_id matches passed user_id
        session_user_id = session_data.get('user_id')
        if not session_user_id or session_user_id != user_id:
            print(f"Error: User ID mismatch in session {session_id}. Expected {session_user_id}, got {user_id}.")
            # Fail all pending tasks for this session due to mismatch
            for url in urls_in_session:
                 if session_data['status'][url]['status'] == 'pending':
                     session_data['status'][url]['status'] = 'failed'
                     session_data['status'][url]['error'] = 'User ID mismatch during processing'
                     session_data['status'][url]['timestamp'] = datetime.now().isoformat()
            return

        try:
            with open(csv_filepath, 'r', newline='', encoding='utf-8') as csvfile:
                fieldnames = ['URL', 'ID', 'Title', 'Meta Description']
                fieldnames.extend([f'H1_{i+1}' for i in range(MAX_H1_TAGS)])
                fieldnames.extend([f'H2_{i+1}' for i in range(MAX_H2_TAGS)])
                fieldnames.extend([f'P_{i+1}' for i in range(MAX_P_TAGS)])
                fieldnames.append('Slug')
                reader = csv.DictReader(csvfile)

                processed_count = 0; updated_count = 0; skipped_count = 0; failed_count = 0

                for row in reader:
                    processed_count += 1
                    url_to_edit = row.get('URL')
                    post_id_str = row.get('ID')
                    print(f"\nProcessing CSV Row {processed_count}: URL={url_to_edit}, ID={post_id_str}")

                    # --- Row Validation ---
                    if not url_to_edit or not post_id_str:
                         print(" - Skipping row: Missing URL or ID.")
                         skipped_count += 1; continue
                    if url_to_edit not in session_data['status']:
                         print(f" - Skipping URL '{url_to_edit}': Not found in session status keys.")
                         skipped_count += 1; continue
                    if post_id_str in ['FETCH_ERROR', 'PARSE_ERROR']:
                         print(f" - Skipping URL '{url_to_edit}': Marked as '{post_id_str}' during CSV generation.")
                         session_data['status'][url_to_edit]['status'] = 'skipped'
                         session_data['status'][url_to_edit]['info'] = f'Skipped due to {post_id_str} during generation'
                         session_data['status'][url_to_edit]['timestamp'] = datetime.now().isoformat()
                         skipped_count += 1; continue
                    try:
                        post_id = int(post_id_str)
                    except (ValueError, TypeError):
                        print(f" - Skipping URL '{url_to_edit}': Invalid Post ID '{post_id_str}'.")
                        session_data['status'][url_to_edit]['status'] = 'failed'
                        session_data['status'][url_to_edit]['error'] = f'Invalid Post ID in CSV: {post_id_str}'
                        session_data['status'][url_to_edit]['timestamp'] = datetime.now().isoformat()
                        failed_count += 1; continue

                    # --- Mark as Updating ---
                    session_data['status'][url_to_edit]['status'] = 'updating'
                    session_data['status'][url_to_edit]['timestamp'] = datetime.now().isoformat()
                    session_data['status'][url_to_edit]['error'] = None
                    session_data['status'][url_to_edit]['info'] = None

                    # --- Main Processing Block for the Row ---
                    try:
                        edited_title = row.get('Title', '')
                        edited_meta = row.get('Meta Description', '')
                        edited_h1s = [row.get(f'H1_{i+1}', '') for i in range(MAX_H1_TAGS)]
                        edited_h2s = [row.get(f'H2_{i+1}', '') for i in range(MAX_H2_TAGS)]
                        edited_ps = [row.get(f'P_{i+1}', '') for i in range(MAX_P_TAGS)]

                        print(f" - Re-fetching original content for Post ID: {post_id} (URL: {url_to_edit})")
                        original_post_data = get_wordpress_content(url_to_edit, website_base_url, user_id)

                        if not original_post_data:
                            raise ValueError("Original post data could not be re-fetched from API (returned None).")

                        original_title = original_post_data.get('title', {}).get('rendered', '')
                        original_html_content = original_post_data.get('content', {}).get('rendered', '')
                        original_meta = ''
                        yoast_json = original_post_data.get('yoast_head_json', {})
                        if yoast_json and 'description' in yoast_json: original_meta = yoast_json['description']
                        elif 'excerpt' in original_post_data and original_post_data['excerpt'].get('rendered'):
                             excerpt_soup = BeautifulSoup(original_post_data['excerpt']['rendered'], 'html.parser')
                             original_meta = excerpt_soup.get_text(strip=True)

                        soup = BeautifulSoup(original_html_content, 'html.parser')
                        h1_tags_found = soup.find_all('h1')
                        h2_tags_found = soup.find_all('h2')
                        p_tags_found = soup.find_all('p')
                        content_changed = False
                        for i, tag in enumerate(h1_tags_found):
                            if i < MAX_H1_TAGS:
                                original_text = tag.get_text(strip=True); edited_text = edited_h1s[i]
                                if original_text != edited_text: tag.string = edited_text; content_changed = True
                        for i, tag in enumerate(h2_tags_found):
                            if i < MAX_H2_TAGS:
                                original_text = tag.get_text(strip=True); edited_text = edited_h2s[i]
                                if original_text != edited_text: tag.string = edited_text; content_changed = True
                        for i, tag in enumerate(p_tags_found):
                            if i < MAX_P_TAGS:
                                original_text = tag.get_text(strip=True); edited_text = edited_ps[i]
                                if original_text != edited_text: tag.string = edited_text; content_changed = True
                        reconstructed_html_content = str(soup)

                        title_changed = original_title != edited_title
                        meta_changed = original_meta != edited_meta
                        changes_detected = title_changed or meta_changed or content_changed

                        if changes_detected:
                            print(f" - Changes detected for Post ID: {post_id}. Preparing update.")
                            payload = {}
                            if title_changed: payload['title'] = edited_title
                            if content_changed: payload['content'] = reconstructed_html_content
                            if meta_changed:
                                # *** VERIFY THIS YOAST KEY ***
                                payload['meta'] = {'_yoast_wpseo_metadesc': edited_meta}

                            if update_wordpress_content_by_id(post_id, payload, website):
                                session_data['status'][url_to_edit]['status'] = 'updated'
                                session_data['status'][url_to_edit]['info'] = 'Content updated successfully.'
                                print(f" - Successfully updated Post ID: {post_id}")
                                updated_count += 1
                            else:
                                raise ValueError("API update request failed (returned False).")
                        else:
                            print(f" - No changes detected for Post ID: {post_id}. Skipping update.")
                            session_data['status'][url_to_edit]['status'] = 'skipped'
                            session_data['status'][url_to_edit]['info'] = 'No changes detected in CSV.'
                            skipped_count += 1

                    # --- Error Handling for this specific row ---
                    except ValueError as ve:
                        print(f"!! ValueError processing row for {url_to_edit}: {ve}")
                        session_data['status'][url_to_edit]['status'] = 'failed'
                        session_data['status'][url_to_edit]['error'] = f'Processing Error: {ve}'
                        failed_count += 1
                    except requests.exceptions.RequestException as re:
                         print(f"!! API Error during process for {url_to_edit}: {re}")
                         session_data['status'][url_to_edit]['status'] = 'failed'
                         session_data['status'][url_to_edit]['error'] = f'API Error: {re}'
                         failed_count += 1
                    except Exception as e:
                        print(f"!! Unexpected Error processing row for {url_to_edit}: {e}")
                        print("--- FULL TRACEBACK ---")
                        traceback.print_exc() # Print the full traceback
                        print("--- END TRACEBACK ---")
                        session_data['status'][url_to_edit]['status'] = 'failed'
                        session_data['status'][url_to_edit]['error'] = f'Unexpected Error: {e}' # Keep original simple msg
                        failed_count += 1
                    session_data['status'][url_to_edit]['timestamp'] = datetime.now().isoformat()

            # --- End of CSV Processing ---
            end_time = datetime.now(); duration = end_time - start_time
            print(f"\n--- Finished Bulk Update Process (Session: {session_id}) ---")
            print(f"Duration: {duration}")
            print(f"Summary: Processed={processed_count}, Updated={updated_count}, Skipped={skipped_count}, Failed={failed_count}")
            final_skipped = 0
            for url, status_info in session_data['status'].items():
                 if status_info['status'] == 'pending':
                     status_info['status'] = 'skipped'; status_info['info'] = 'URL not found in uploaded CSV'
                     status_info['timestamp'] = datetime.now().isoformat(); final_skipped +=1
            if final_skipped > 0: print(f"Marked {final_skipped} URLs (not in CSV) as skipped.")

        # --- Error Handling for File/CSV Reading ---
        except FileNotFoundError:
            print(f"Error: Uploaded CSV file not found at {csv_filepath}")
            for url in urls_in_session:
                session_data['status'][url]['status'] = 'failed'
                session_data['status'][url]['error'] = 'Uploaded CSV not found during processing'
                session_data['status'][url]['timestamp'] = datetime.now().isoformat()
        except Exception as e:
            print(f"An error occurred while reading or processing the CSV file: {e}")
            traceback.print_exc()
            for url in urls_in_session:
                if session_data['status'][url]['status'] in ['pending', 'updating']:
                    session_data['status'][url]['status'] = 'failed'
                    session_data['status'][url]['error'] = f'CSV Processing Error: {e}'
                    session_data['status'][url]['timestamp'] = datetime.now().isoformat()
        # --- Cleanup Uploaded File ---
        finally:
            try:
                if os.path.exists(csv_filepath):
                    os.remove(csv_filepath); print(f" - Cleaned up uploaded file: {csv_filepath}")
            except OSError as ose: print(f" - Warning: Could not remove uploaded file {csv_filepath}: {ose}")


@apps.route('/bulk-edit/status/<session_id>')
@login_required
def bulk_edit_status(session_id):
    """Displays the status page for a bulk edit session."""
    if session_id not in bulk_edit_sessions:
        flash("Bulk edit session not found or expired.", 'error')
        # *** Ensure this endpoint name is correct for your app ***
        return redirect(url_for('apps.bulk_page_editor'))

    # Security Check: Ensure user viewing status owns the session
    session_user_id = bulk_edit_sessions[session_id].get('user_id')
    if not session_user_id or session_user_id != current_user.id:
         flash("Session mismatch or access denied.", 'error')
         # *** Ensure this endpoint name is correct for your app ***
         return redirect(url_for('apps.bulk_page_editor'))

    session_data = bulk_edit_sessions[session_id]
    return render_template('dashboards/bulk_edit_status.html',
                           session_id=session_id, session_data=session_data)


@apps.route('/bulk-edit/status/data/<session_id>')
@login_required
def bulk_edit_status_data(session_id):
    """Returns the status data as JSON for AJAX polling."""
    if session_id not in bulk_edit_sessions:
        return jsonify({"error": "Session not found"}), 404

    # Security Check: Ensure user requesting data owns the session
    session_user_id = bulk_edit_sessions[session_id].get('user_id')
    if not session_user_id or session_user_id != current_user.id:
         return jsonify({"error": "Access denied"}), 403

    return jsonify(bulk_edit_sessions[session_id].get('status', {}))

# --- Optional: Add route/mechanism to clear old sessions ---
# def clear_old_sessions(): ...

# --- Register Blueprint (if using blueprints) ---
# In your main app factory or app.py:
# from .apps import apps as apps_blueprint # Adjust import path if needed
# app.register_blueprint(apps_blueprint) # Optional: add url_prefix='/tools'
















# from flask import Blueprint,render_template,jsonify,request,redirect,url_for,json
# from flask_login import login_required

# apps = Blueprint('apps',__name__,template_folder='templates',
#     static_folder='static',)
    
# from .models import Dashboard, db

# @apps.route('/apps/dashboard', methods=['GET', 'POST'])
# def dashboard():
#     if request.method == 'POST':
#         # Handle the form submission to add a new Dashboard item
#         service_id = request.form.get('service_id')
#         quota = request.form.get('quota')
#         json_key = request.form.get('json_key')

#         # Add the new Dashboard item to the database
#         new_dashboard_item = Dashboard(service_id=service_id, quota=quota, json_key=json_key)
#         db.session.add(new_dashboard_item)
#         db.session.commit()
        
#         # Redirect or render the template with the updated list of Dashboard items
#         return redirect(url_for('apps.dashboard'))
    
#     dashboard_items = Dashboard.query.all()
#     return render_template('apps/api-main.html', dashboard_items=dashboard_items)
# @apps.route('/add_dashboard_item', methods=['POST'])
# def add_dashboard_item():
#     if request.method == 'POST':
#         service_id = request.form.get('serviceId')
#         quota = request.form.get('quota')
#         json_key = request.form.get('jsonKey')

#         # Add the new Dashboard item to the database
#         new_dashboard_item = Dashboard(service_id=service_id, quota=quota, json_key=json_key)
#         db.session.add(new_dashboard_item)
#         db.session.commit()

#         # Return a JSON response with the new item's data
#         return jsonify({"success": True, "data": {"id": new_dashboard_item.id, "service_id": new_dashboard_item.service_id, "quota": new_dashboard_item.quota, "json_key": new_dashboard_item.json_key}})
    
    
# @apps.route('/edit_dashboard_item', methods=['POST'])
# def edit_dashboard_item():
#     dashboard_id = request.form.get('dashboardId')
#     name=request.form.get('name')
#     service_id = request.form.get('serviceId')
#     quota = request.form.get('quota')
#     json_key = request.form.get('jsonKey')

#     # Check if it's a new item or an existing item
#     if dashboard_id:
#         # Find the existing Dashboard item in the database
#         dashboard_item = Dashboard.query.get(dashboard_id)

#         if dashboard_item:
#             # Update the existing Dashboard item attributes
#             dashboard_item.name=name
#             dashboard_item.service_id = service_id
#             dashboard_item.quota = quota
#             dashboard_item.json_key = json_key

#             db.session.commit()

#             # If it's an AJAX request, return JSON response
#             if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
#                 return jsonify({"success": True, "data": {"id": dashboard_item.id,"name":dashboard_item.name, "service_id": dashboard_item.service_id, "quota": dashboard_item.quota, "json_key": dashboard_item.json_key}})
#         else:
#             return jsonify({'success': False, 'message': 'Dashboard item not found'})
#     else:
#         # It's a new item, create and add it to the database
#         new_dashboard_item = Dashboard(name=name,service_id=service_id, quota=quota, json_key=json_key)
#         db.session.add(new_dashboard_item)
#         db.session.commit()

#         # If it's an AJAX request, return JSON response
#         if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
#             return jsonify({"success": True, "data": {"id": new_dashboard_item.id, "name":new_dashboard_item.name,"service_id": new_dashboard_item.service_id, "quota": new_dashboard_item.quota, "json_key": new_dashboard_item.json_key}})
        
        
        

# @apps.route('/delete_dashboard_item', methods=['POST'])
# def delete_dashboard_item():
#     dashboard_id = request.form.get('dashboardId')

#     # Find the Dashboard item in the database
#     dashboard_item = Dashboard.query.get(dashboard_id)

#     if dashboard_item:
#         # Delete the Dashboard item from the database
#         db.session.delete(dashboard_item)
#         db.session.commit()

#         return jsonify({'success': True, 'message': 'Dashboard item deleted successfully'})
#     else:
#         return jsonify({'success': False, 'message': 'Dashboard item not found'})



# # INDEXING PART STARTS HERE
# from bs4 import BeautifulSoup
# import requests


# # Function to check SEO best practices
# def check_seo(url):
#     # Check if url scheme is present
#     if not url.startswith('http://') and not url.startswith('https://'):
#         url = 'http://' + url

#     seo_results = {}
#     seo_results['url'] = url  # Add the URL to SEO results

#     # Get the webpage content
#     response = requests.get(url)
#     soup = BeautifulSoup(response.text, 'html.parser')

#     # Check for title tag
#     title = soup.find('title')
#     seo_results['title'] = title.string if title else None

#     # Check for meta description
#     meta_description = soup.find('meta', attrs={'name': 'description'})
#     seo_results['meta_description'] = meta_description["content"] if meta_description else None

#     # Check for h1 tag and count them
#     h1_tags = soup.find_all('h1')
#     seo_results['h1_tags_count'] = len(h1_tags)

#     # Check for alt attributes in images
#     images = soup.find_all('img')
#     alt_images = [img for img in images if img.has_attr('alt') and img['alt'].strip() != '']
#     seo_results['images_with_alt'] = len(alt_images)
#     seo_results['total_images'] = len(images)

#     # Check for robots.txt
#     robot_url = url + "/robots.txt"
#     response = requests.get(robot_url)
#     seo_results['robots_txt_exists'] = response.status_code == 200

#     return seo_results


# from google.oauth2.service_account import Credentials
# from googleapiclient.discovery import build

# # Function to index URL
# def index_url(credentials, url):
#     # Check if url scheme is present
#     if not url.startswith('http://') and not url.startswith('https://'):
#         url = 'http://' + url

#     # Build the service
#     service = build('indexing', 'v3', credentials=credentials)
#     url_notification_metadata = {
#         'url': url,
#         'type': 'URL_UPDATED'
#     }
#     # Execute the request
#     response = service.urlNotifications().publish(body=url_notification_metadata).execute()
#     return response


# @apps.route('/handle_indexing_request', methods=['POST'])
# def handle_indexing_request():
#     urls_input = request.form.get('urlsInput')
#     selected_name = request.form.get('selectedWebsite')

#     # Assuming Dashboard is a SQLAlchemy model
#     dashboard_item = Dashboard.query.filter_by(name=selected_name).first()

#     if dashboard_item:
#         json_key = dashboard_item.json_key
#         credentials = Credentials.from_service_account_info(json.loads(json_key))
#         urls = urls_input.split('\n') if urls_input else []
#         indexing_results = []
#         seo_results = []  # Initialize SEO results list

#         for url in urls:
#             # Index URL
#             response = index_url(credentials, url)
#             try:
#                 indexing_result = {
#                     'url': url,
#                     'indexing_status': response['urlNotificationMetadata']['latestUpdate']['type'],
#                     'notify_time': response['urlNotificationMetadata']['latestUpdate']['notifyTime'],
#                     'error_message': response['errorMessage']
#                 }
#             except KeyError as e:
#                 indexing_result = {
#                     'url': url,
#                     'indexing_status': response['urlNotificationMetadata']['latestUpdate']['type'],
#                     'notify_time': response['urlNotificationMetadata']['latestUpdate']['notifyTime'],
#                     'error_message': 'N/A'   # Set a default value if the field is not present
#                 }

#             indexing_results.append(indexing_result)

#             # Check SEO for each URL
#             seo_result = check_seo(url)
#             seo_results.append(seo_result)

#         # Prepare response JSON object
#         response_data = {
#             'success': True,
#             'indexing_results': indexing_results,
#             'seo_results': seo_results  # Include SEO results data
#         }

#         # Return JSON response
#         return jsonify(response_data)

#     # If dashboard item not found, return error response
#     return jsonify({"success": False, "message": "Website not found"})

# @apps.route('/apps/indexing')
# def index_view():
#     dashboard_items = Dashboard.query.all()  # Query the database for dashboard items
#     return render_template('apps/api-index.html', dashboard_items=dashboard_items)



# # This is Single editor

# # WEBSITE CONTENT EDITOR STARTS  HERE
# # apps.py
# from urllib.parse import urlparse
# import csv
# import json


# @apps.route('/use_api', methods=['GET'])
# @login_required
# def use_api():
#     # Fetch API details for the logged-in user
#     website = Website.query.filter_by(user_id=current_user.id).first()
    
#     if not website:
#         return jsonify({"error": "No website information found for this user"}), 404
    
#     API_ENDPOINT = website.website_url
#     AUTH_CREDENTIALS = website.api_key
    
#     # Example: Making an API request with these credentials
#     headers = {"Authorization": f"Bearer {AUTH_CREDENTIALS}"}
#     try:
#         response = requests.get(API_ENDPOINT, headers=headers)
#         response.raise_for_status()  # Raise an error for bad HTTP status codes
        
#         return jsonify(response.json())
#     except requests.exceptions.RequestException as e:
#         return jsonify({"error": str(e)}), 500








# def extract_domain(url):
#     parsed_url = urlparse(url)
#     domain = f"{parsed_url.scheme}://{parsed_url.netloc}/"
#     print(f"Extracted Domain: {domain}")  # Debugging: Log extracted domain
#     return domain

# def get_website_for_url(url):
#     domain = extract_domain(url)
#     print(f"Extracted Domain: {domain}")  # Debugging: Log extracted domain
#     website = Website.query.filter_by(user_id=current_user.id, website_url=domain).first()
#     print(f"Website Query Result: {website}")  # Debugging: Log query result
#     return website

# def get_wordpress_content(url):
#     # Find matching website based on input URL
#     website = get_website_for_url(url)
#     if not website:
#         raise ValueError("No matching website found for this URL")
    
#     # Assign API credentials dynamically
#     API_ENDPOINT = website.website_url
#     AUTH_CREDENTIALS = f"Bearer {website.api_key}"

#     slug = urlparse(url).path.split('/')[-2]
#     headers = {'Authorization': AUTH_CREDENTIALS}
#     params = {'slug': slug, '_fields': 'id,title,content,yoast_head'}

#     response = requests.get(f"{API_ENDPOINT}/wp-json/wp/v2/posts", headers=headers, params=params)
#     print(headers)
#     print(f"{API_ENDPOINT}/wp-json/wp/v2/posts")
    
#     if response.status_code == 200:
#         post_data = response.json()
#         if post_data:
#             return post_data[0]
#         else:
#             return None
#     else:
#         return None




# def update_wordpress_content(post_id, data):
#     website = Website.query.filter_by(user_id=current_user.id).first()
#     if not website:
#         raise ValueError("No website information found for this user")
    
#     # Assign API credentials dynamically
#     API_ENDPOINT = website.website_url
#     AUTH_CREDENTIALS = f"Bearer {website.api_key}"

#     """Updates content of a WordPress post using its REST API."""
#     headers = {'Content-Type': 'application/json', 'Authorization': AUTH_CREDENTIALS}
#     #api_url = f"{API_ENDPOINT}wp-json/wp/v2/posts/{post_id}"

#     api_url = f"{website.website_url}/wp-json/wp/v2/posts/{post_id}"

#     response = requests.put(api_url, headers=headers, json=data)
#     if response.ok:
#         return True
#     else:
#         return False

# @apps.route('/apps/single-page-editor')
# def single_page_editor():
#     return render_template('dashboards/single-page-editor.html')

# @apps.route('/fetch-content', methods=['POST'])
# def fetch_content():
#     data = request.get_json()
#     url = data.get('url')
#     post_data = get_wordpress_content(url)
#     if post_data:
#         title = post_data['title']['rendered']
#         content = post_data['content']['rendered']
#         yoast_head = post_data['yoast_head']
#         soup = BeautifulSoup(content, 'html.parser')
#         soup_head = BeautifulSoup(yoast_head, 'html.parser')
#         description_tag = soup_head.find('meta', property='og:description')
#         description = description_tag.get('content') if description_tag else "" 
#         headers = {}
#         for tag in ['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'img']:
#             elements = soup.find_all(tag)
#             for i, el in enumerate(elements):
#                 if tag == 'img':
#                     headers[f'{tag}_{i + 1}_alt'] = el.get('alt', '')
#                 else:
#                     headers[f'{tag}_{i + 1}'] = el.text.strip()

#         return jsonify({'title': title, 'headers': headers, 'description': description})
#     else:
#         return jsonify({'error': 'Content not found'}), 404

# @apps.route('/update-content', methods=['POST'])
# def update_content():
#     data = request.get_json()
#     url = data.get('url')
#     new_title = data.get('title')
#     new_description = data.get('description')
#     new_headers = data.get('headers')

#     post_data = get_wordpress_content(url)
#     if post_data:
#         post_id = post_data['id']
#         content = post_data['content']['rendered']
#         yoast_head = post_data['yoast_head']
#         soup = BeautifulSoup(content, 'html.parser')
#         soup_head = BeautifulSoup(yoast_head, 'html.parser')

#         # Update the title
#         title_tag = soup_head.find('title') 
#         if new_title:
#             title_tag.string = new_title

#         # Update the description 
#         description_tag = soup_head.find('meta', property='og:description')
#         if description_tag:
#             description_tag['content'] = new_description
#         else:
#             # Handle the case where the tag doesn't exist 
#             print("Warning: <meta property='og:description'> tag not found. Creating a new tag.")
#             new_tag = soup_head.new_tag('meta', property='og:description', content=new_description)
#             soup_head.head.append(new_tag) 

#         # Update other headers
#         for key, value in new_headers.items():
#             if key.startswith(('h1_', 'h2_', 'h3_', 'h4_', 'h5_', 'h6_', 'p_')):
#                 tag, index = key.split('_')[:2]
#                 index = int(index) - 1
#                 element = soup.find_all(tag)[index]
#                 if element:  # Check if the element is found
#                     element.string = value
#                 else:
#                     print(f"Warning: Element not found for key: {key}")
#             elif key.startswith('img_'):
#                 # Assuming keys are like img_1_alt, img_2_alt...
#                 _, index, _ = key.split('_')
#                 index = int(index) - 1
#                 try:  
#                     img = soup.find_all('img')[index]
#                     img['alt'] = value
#                 except IndexError:
#                     print(f"Warning: No img tag found for index {index}. Skipping...") 

#         payload = {
#             #entry title
#             'title': new_title,
#             'content': str(soup),           
#             "yoast_meta": {
#                     # Title bar title
#                     "yoast_wpseo_title": new_title,
#                     "yoast_wpseo_metadesc": new_description,
#                     "yoast_wpseo_canonical": "",
#                     "yoast_wpseo_facebook_title": "",
#                     "yoast_wpseo_facebook_description": "",
#                     "yoast_wpseo_facebook_type": "post",
#                     "yoast_wpseo_facebook_image": "",
#                     "yoast_wpseo_twitter_title": "",
#                     "yoast_wpseo_twitter_description": "",
#                     "yoast_wpseo_twitter_image": "",
#                     "yoast_wpseo_social_url": url,
#                     "yoast_wpseo_company_or_person": "company",
#                     "yoast_wpseo_person_name": "",
#                     "yoast_wpseo_company_name": "",
#                     "yoast_wpseo_company_logo": "",
#                     "yoast_wpseo_website_name": "",
#                     "yoast_wpseo_social_defaults": {
#                         "facebook_site": "",
#                         "instagram_url": "",
#                         "linkedin_url": "",
#                         "myspace_url": "",
#                         "og_default_image": "",
#                         "og_default_image_id": "",
#                         "og_frontpage_title": "",
#                         "og_frontpage_desc": "",
#                         "og_frontpage_image": "",
#                         "og_frontpage_image_id": "",
#                         "opengraph": 'true',
#                         "pinterest_url": "",
#                         "pinterestverify": "",
#                         "twitter": 'true',
#                         "twitter_site": "",
#                         "twitter_card_type": "summary_large_image",
#                         "youtube_url": "",
#                         "wikipedia_url": "",
#                         "other_social_urls": [],
#                         "mastodon_url": ""
#                     }
#             }
#         }


#         if update_wordpress_content(post_id, payload):
#             return jsonify({'message': 'Content updated successfully'})
#         else:
#             return jsonify({'error': 'Failed to update content'}), 500
#     else:
#         return jsonify({'error': 'Content not found'}), 404





# from flask import Blueprint, render_template, request, jsonify, redirect, url_for
# from flask_login import login_required, current_user
# from .models import Website, db


# # Route to render the Manage Website page
# @apps.route('/apps/manage-websites')
# @login_required
# def manage_websites():
#     websites = Website.query.filter_by(user_id=current_user.id).all()
#     print("Websites:", websites)  # Debugging: Print websites to ensure data is fetched
#     return render_template('dashboards/manage-websites.html', websites=websites)


# # Route to handle adding a new website@apps.route('/apps/add-website', methods=['POST'])
# @apps.route('/apps/add-website', methods=['POST'])
# @login_required
# def add_website():
#     # Get form data
#     website_name = request.form.get('website_name')
#     website_url = request.form.get('website_url')  # Get website URL from form
#     api_key = request.form.get('api_key')
#     description = request.form.get('description')

#     # Add new website to the database
#     new_website = Website(
#         user_id=current_user.id,
#         website_name=website_name,
#         website_url=website_url,
#         api_key=api_key,
#         description=description
#     )
#     db.session.add(new_website)
#     db.session.commit()

#     return redirect(url_for('apps.manage_websites')) 



# # Route to handle deleting a website
# @apps.route('/apps/delete-website/<int:website_id>', methods=['POST'])
# @login_required
# def delete_website(website_id):
#     # Find the website by ID and delete it
#     website = Website.query.filter_by(id=website_id, user_id=current_user.id).first()
#     if website:
#         db.session.delete(website)
#         db.session.commit()
#         return jsonify({'success': True, 'message': 'Website deleted successfully'})
    
#     return jsonify({'success': False, 'message': 'Website not found'})



























# # Multi-page editor starts here



# @apps.route('/apps/multi-page-editor')
# def multi_page_editor():
#     return render_template('dashboards/multi-page-editor.html')

# @apps.route('/fetch-multi-page-content', methods=['POST'])
# def fetch_multi_page_content():
#     pass

# from flask import Flask, flash, logging, redirect, render_template, render_template_string, request, jsonify, send_file, send_from_directory, url_for
# from urllib.parse import urlparse
# import requests
# from bs4 import BeautifulSoup
# import csv
# from werkzeug.utils import secure_filename
# import os

# @apps.route('/bulk-editor', methods=['GET', 'POST'])
# @login_required
# def bulk_editor():
#     if request.method == 'POST':
#         websites = request.form.getlist('url')
#         return render_template('bulk_editor_step2.html', websites=websites)
#     return render_template('bulk_editor_step1.html')

# @apps.route('/download-csv/<filename>')
# @login_required
# def download_csv(filename):
#     return send_file(os.path.join(apps.config['UPLOAD_FOLDER'], filename), as_attachment=True)


# import shutil
# from flask_login import login_required, current_user
# from datetime import datetime

# def clear_user_uploads_folder(user_folder_path):
#     """
#     Deletes all files in the specified user's folder.
#     """
#     if os.path.exists(user_folder_path):
#         for filename in os.listdir(user_folder_path):
#             file_path = os.path.join(user_folder_path, filename)
#             try:
#                 if os.path.isfile(file_path) or os.path.islink(file_path):
#                     os.unlink(file_path)
#                 elif os.path.isdir(file_path):
#                     shutil.rmtree(file_path)
#             except Exception as e:
#                 print(f'Failed to delete {file_path}. Reason: {e}')


# @apps.route('/upload-csv', methods=['GET', 'POST'])
# @login_required
# def upload_csv():
#     if request.method == 'POST':
#         if 'csv_file' not in request.files:
#             return redirect(request.url)

#         file = request.files['csv_file']
#         if file.filename == '':
#             return redirect(request.url)

#         if file and file.filename.endswith('.csv'):
#             user_id = current_user.id  # Assuming you have a user ID from the login system
#             user_folder = os.path.join(apps.root_path, 'uploads', str(user_id))
            
#             # Clear the user's uploads folder before saving the new file
#             clear_user_uploads_folder(user_folder)
            
#             if not os.path.exists(user_folder):
#                 os.makedirs(user_folder)
                
#             # Generate a unique filename using timestamp
#             timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
#             secure_filename = f'edited_bulk_editor_data_{timestamp}.csv'
#             csv_filepath = os.path.join(user_folder, secure_filename)
#             file.save(csv_filepath)

#             return redirect(url_for('apps.process_uploaded_csv', filename=secure_filename))

#     html_content = '''
#     {% extends "partials/base.html" %}

#     {% block title %}Upload CSV{% endblock title %}

#     {% block extra_css %}
#     <!-- Add any additional CSS files needed specifically for this page -->
#     <link href="{{ url_for('static', filename='libs/jsvectormap/dist/css/jsvectormap.min.css') }}" rel="stylesheet" type="text/css" />
#     <style>
#         .file-input {
#             cursor:pointer;
#             display: block;
#             margin: 20px auto;
#             padding: 10px;
#             border: 1px solid #ccc;
#             border-radius: 5px;
#             width: calc(100% - 24px);
#             font-size: 16px;
#         }
#         .upload-button {
#             background-color: #5ea3cb;
#             color: white;
#             border: none;
#             padding: 10px 20px;
#             cursor: pointer;
#             border-radius: 5px;
#             transition: background-color 0.3s;
#             font-size: 16px;
#             margin-top: 10px;
#         }
#         .upload-button:hover {
#             background-color: #4a8abf;
#         }
#     </style>
#     {% endblock extra_css %}

#     {% block content %}
#     <div class="main-content">
#         <div class="page-content">
#             <div class="container-fluid">
#                 <div class="row">
#                     <div class="col-lg-12">
#                         <div class="card">
#                             <div class="card-header align-items-center d-flex">
#                                 <h4 class="card-title mb-0 flex-grow-1">Upload CSV File</h4>
#                             </div>
#                             <div class="card-body">
#                                 <div class="container">
#                                     <h1>Upload CSV File</h1>
#                                     <form method="post" enctype="multipart/form-data">
#                                         <input type="file" name="csv_file" class="file-input" required>
#                                         <input type="submit" value="Upload" class="upload-button">
#                                     </form>
#                                 </div>
#                             </div>
#                         </div>
#                     </div>
#                 </div><!-- end row -->
#             </div><!-- container-fluid -->
#         </div><!-- End Page-content -->
#     </div><!-- end main content-->
#     {% endblock content %}

#     {% block footer %}
#     {% include "partials/footer.html" %}
#     {% endblock footer %}

#     {% block extra_js %}
#     <!-- Add any additional JS files needed specifically for this page -->
#     {% endblock extra_js %}
#     '''
#     return render_template_string(html_content)

# def read_csv_to_dict(filepath):
#     with open(filepath, 'r', newline='', encoding='utf-8') as csvfile:
#         reader = csv.DictReader(csvfile)
#         return [row for row in reader]

# def compare_csv_dicts(old_csv, new_csv):
#     updates = {}
#     for url, new_row in new_csv.items():
#         if url not in old_csv or old_csv[url] != new_row:
#             updates[url] = new_row
#     return updates

# @apps.route('/process-uploaded-csv/<filename>', methods=['GET', 'POST'])
# @login_required
# def process_uploaded_csv(filename):
#     if request.method == 'POST':
#         user_id = current_user.id
#         csv_filepath = os.path.join(apps.root_path, 'uploads', str(user_id), filename)

#         try:
#             csv_data = read_csv_to_dict(csv_filepath)
#         except FileNotFoundError:
#             print(f'CSV file not found: {csv_filepath}')
#             flash('CSV file not found.', 'error')
#             return redirect(url_for('apps.upload_csv'))
#         except Exception as e:
#             print(f'Error processing CSV: {e}')
#             flash(f'Error reading CSV: {e}', 'error')
#             return redirect(url_for('apps.upload_csv'))

#         for row in csv_data:
#             url = row.get('URL')
#             new_title = row.get('Title')
#             new_description = row.get('Description')
#             try:
#                 post_data = get_wordpress_content(url)
#                 if not post_data:
#                     flash(f'Failed to find post for URL: {url}.', 'error')
#                     continue

#                 post_id = post_data['id']
#                 print(f'Updating post with ID {post_id} for URL: {url}') 
#                 content = post_data['content']['rendered']
#                 yoast_head = post_data['yoast_head']
#                 soup = BeautifulSoup(content, 'html.parser')
#                 soup_head = BeautifulSoup(yoast_head, 'html.parser')
#                 print(f'Updating post ID {post_id} with updated content')

#                 # Update title in content and yoast_head
#                 title_tag = soup_head.find('title')
#                 if title_tag:
#                     title_tag.string = new_title
#                 else:
#                     new_title_tag = soup_head.new_tag('title')
#                     new_title_tag.string = new_title
#                     soup_head.head.append(new_title_tag)

#                 # Update description in yoast_head
#                 description_tag = soup_head.find('meta', property='og:description')
#                 if description_tag:
#                     description_tag['content'] = new_description
#                 else:
#                     new_description_tag = soup_head.new_tag('meta', property='og:description', content=new_description)
#                     soup_head.head.append(new_description_tag)

#                 # Update other headers (H1, H2, etc.)
#                 for key, value in row.items():
#                     if key in ['URL', 'Title', 'Description']:
#                         continue  # Skip these, they are handled separately

#                     parts = key.split(' ')
#                     if len(parts) == 3:
#                         tag, index, _ = parts  # Split into three parts
#                         tag = tag.lower()
#                         index = int(index) - 1
#                         try:
#                             element = soup.find_all(tag)[index]
#                             if element:
#                                 element.string = value
#                         except IndexError:
#                             pass
#                             #flash(f"Element not found for key: {key} in URL: {url}", 'warning')
#                     else:
#                         flash(f"Unexpected key format: {key}", 'warning')
#                 print('before updated_content')
#                 updated_content = str(soup)
#                 payload = {
#                     'title': new_title,
#                     'content': updated_content,
#                     'yoast_head_json': {'title': new_title},
#                     'yoast_meta': {
#                         'yoast_wpseo_title': new_title,
#                         "yoast_wpseo_metadesc": new_description,
#                         }
#                 }

#                 if update_wordpress_content(post_id, payload):
#                     flash(f'Content updated successfully for URL: {url}', 'success')
#                 else:
#                     flash(f'Failed to update content for URL: {url}', 'error')

#             except Exception as e:
#                 flash(f'Error processing URL {url}: {e}', 'error')
#                 continue

#         flash('Updates processed successfully.', 'success')
#         return render_template('dashboards/process-csv.html')

#     return render_template('dashboards/process-csv.html')




# def fetch_page_content(url):
#     post_data = get_wordpress_content(url)
#     if post_data:
#         title = post_data['title']['rendered']
#         content = post_data['content']['rendered']
#         yoast_head = post_data['yoast_head']
#         soup = BeautifulSoup(content, 'html.parser')
#         soup_head = BeautifulSoup(yoast_head, 'html.parser')

#         description_tag = soup_head.find('meta', property='og:description')
#         description = description_tag.get('content') if description_tag else ""

#         headers = {}
#         for tag in ['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'img']:
#             elements = soup.find_all(tag)
#             for i, el in enumerate(elements):
#                 if tag == 'img':
#                     headers[f'{tag}_{i + 1}_alt'] = el.get('alt', '')
#                 else:
#                     headers[f'{tag}_{i + 1}'] = el.text.strip()

#         return {'title': title, 'headers': headers, 'description': description}
#     return None
# @apps.route('/fetch-contents', methods=['POST'])
# @login_required
# def fetch_contents():
#     data = request.json
#     urls = data.get('urls', [])
#     all_content = {}
#     for url in urls:
#         try:
#             content = fetch_page_content(url)
#             if content:
#                 all_content[url] = content
#             else:
#                 all_content[url] = {'error': 'Content not found'}
#         except Exception as e:
#             all_content[url] = {'error': str(e)}
#     return jsonify(all_content)

# @apps.route('/static/<path:filename>', methods=['GET'])
# @login_required
# def serve_static(filename):
#     return send_from_directory(os.path.join(apps.root_path, 'velzon', 'static'), filename)

# @apps.route('/generate-csv-file', methods=['POST'])
# @login_required
# def generate_csv_file():
#     try:
#         website_urls = request.json.get('website_urls')
#         csv_filename = 'data.csv'
#         csv_filepath = os.path.join(apps.root_path, 'static', csv_filename)

#         # Read existing CSV data if file exists
#         existing_data = {}
#         if os.path.isfile(csv_filepath):
#             with open(csv_filepath, 'r', encoding='utf-8') as csvfile:
#                 reader = csv.DictReader(csvfile)
#                 for row in reader:
#                     existing_data[row['URL']] = row

#         for url in website_urls:
#             try:
#                 post_data = get_wordpress_content(url)
#                 if post_data:
#                     title = post_data['title']['rendered']
#                     content = post_data['content']['rendered']
#                     yoast_head = post_data['yoast_head']
#                     soup = BeautifulSoup(content, 'html.parser')
#                     soup_head = BeautifulSoup(yoast_head, 'html.parser')

#                     description_tag = soup_head.find('meta', property='og:description')
#                     description = description_tag.get('content') if description_tag else ""

#                     headers = {}
#                     for tag in ['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'img']:
#                         elements = soup.find_all(tag)
#                         for i, el in enumerate(elements):
#                             if tag == 'img':
#                                 headers[f'{tag}_{i + 1}_alt'] = el.get('alt', '')
#                             else:
#                                 headers[f'{tag}_{i + 1}'] = el.text.strip()

#                     url_data = {
#                         'URL': url,
#                         'Title': title,
#                         'Description': description
#                     }

#                     # Fill in H1 tags
#                     for i in range(1, 16):
#                         url_data[f'H1 {i} Tag'] = headers.get(f'h1_{i}', '')

#                     # Fill in H2 tags
#                     for i in range(1, 16):
#                         url_data[f'H2 {i} Tag'] = headers.get(f'h2_{i}', '')

#                     # Fill in H3 tags
#                     for i in range(1, 16):
#                         url_data[f'H3 {i} Tag'] = headers.get(f'h3_{i}', '')

#                     # Fill in P tags
#                     for i in range(1, 91):
#                         url_data[f'P {i} Tag'] = headers.get(f'p_{i}', '')

#                     existing_data[url] = url_data

#             except Exception as e:
#                 apps.logger.error(f"Error processing URL {url}: {e}")
#                 continue

#         # Save updated data to CSV file
#         with open(csv_filepath, 'w', newline='', encoding='utf-8') as csvfile:
#             fieldnames = ['URL', 'Title', 'Description']
#             fieldnames += [f'H1 {i} Tag' for i in range(1, 16)]
#             fieldnames += [f'H2 {i} Tag' for i in range(1, 16)]
#             fieldnames += [f'H3 {i} Tag' for i in range(1, 16)]
#             fieldnames += [f'P {i} Tag' for i in range(1, 91)]
#             writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
#             writer.writeheader()
#             for row in existing_data.values():
#                 writer.writerow(row)

#         # Return JSON response with CSV filename
#         return jsonify({'csv_filename': csv_filename})

#     except Exception as e:
#         apps.logger.error(f"Failed to generate CSV file: {e}")
#         return jsonify({'error': 'Failed to generate CSV file.'}), 500

# @apps.route('/static/<path:filename>', methods=['GET'])
# @login_required
# def download_file(filename):
#     return send_from_directory(os.path.join(apps.root_path, 'velzon', 'static'), filename, as_attachment=True)









# # # /apps/content-automation Part starts here

# # from flask import Blueprint, render_template, jsonify, request
# # from openai import OpenAI
# # import requests

# # # # Define the Blueprint
# # # apps = Blueprint('apps', __name__, template_folder='templates', static_folder='static')

# # # Initialize OpenAI client
# # client = OpenAI(api_key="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")

# # # WordPress API credentials
# # WORDPRESS_API_URL = "http://nepaligadgets.com/wp-json/wp/v2/posts"
# # WORDPRESS_API_TOKEN = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOjEsIm5hbWUiOiJzYXJhayIsImlhdCI6MTczOTI5ODg2NSwiZXhwIjoxODk2OTc4ODY1fQ.ovuoSp012_xREpQXSg16KHezPWXVjcjlfcSePS5Y1mc"

# # @apps.route('/apps/content-automation')
# # def contentAutomation():
# #     return render_template('dashboards/content-automation.html')


# # @apps.route('/generate-ideas', methods=['POST'])
# # def generate_ideas():
# #     """
# #     Generates blog post ideas using OpenAI's GPT-4 model.
# #     """
# #     try:
# #         # Get the topic or keywords from the request
# #         data = request.json
# #         topic = data.get('topic', '')

# #         if not topic:
# #             return jsonify({'success': False, 'error': 'Please provide a topic or keywords.'}), 400

# #         # Use OpenAI to generate blog ideas
# #         prompt = f"""
# #         Generate 10 creative and SEO-friendly blog post ideas for the topic: "{topic}". 
# #         Ensure they are engaging and relevant to current trends.
# #         """
# #         response = client.chat.completions.create(
# #             model="gpt-4",
# #             messages=[{"role": "user", "content": prompt}],
# #             max_tokens=500,
# #             temperature=0.7
# #         )

# #         # Extract ideas from the response
# #         ideas_text = response.choices[0].message.content.strip()
# #         ideas = [idea.strip() for idea in ideas_text.split('\n') if idea.strip()]

# #         return jsonify({'success': True, 'ideas': ideas})

# #     except Exception as e:
# #         return jsonify({'success': False, 'error': str(e)}), 500


# # @apps.route('/generate-content', methods=['POST'])
# # def generate_content():
# #     """
# #     Generates detailed blog content for a selected idea in html which will be suitable for wordpress.
# #     """
# #     try:
# #         # Get the selected idea from the request
# #         data = request.json
# #         idea = data.get('idea', '')

# #         if not idea:
# #             return jsonify({'success': False, 'error': 'Please provide a blog post idea.'}), 400

# #         # Use OpenAI to generate detailed content with proper structure and SEO elements
# #         prompt = f"""
# #         Write a detailed SEO-optimized blog post with atleast 1200 words in html which will be suitable for wordpress upload directly about: "{idea}". Include:
# #         - A compelling title (H1).
# #         - An engaging introduction.
# #         - Subheadings (H2, H3) with relevant keywords.
# #         - A table of contents.
# #         - Bullet points or numbered lists where appropriate.
# #         - A meta description (under 160 characters).
# #         - Image suggestions with alt text descriptions.
# #         """
# #         response = client.chat.completions.create(
# #             model="gpt-4",
# #             messages=[{"role": "user", "content": prompt}],
# #             max_tokens=2000,
# #             temperature=0.7
# #         )

# #         # Extract generated content from the response
# #         content_text = response.choices[0].message.content.strip()

# #         # Generate a meta description using a separate prompt
# #         meta_prompt = f"Generate an SEO-friendly meta description for this blog post: {content_text[:500]}"
        
# #         meta_response = client.chat.completions.create(
# #             model="gpt-4",
# #             messages=[{"role": "user", "content": meta_prompt}],
# #             max_tokens=50,
# #             temperature=0.7
# #         )
        
# #         meta_description = meta_response.choices[0].message.content.strip()

# #         return jsonify({'success': True, 'title': idea, 'content': content_text, 'meta_description': meta_description})

# #     except Exception as e:
# #         return jsonify({'success': False, 'error': str(e)}), 500


# # @apps.route('/publish-content', methods=['POST'])
# # def publish_content():
# #     """
# #     Publishes the generated content to WordPress using its REST API.
# #     """
# #     try:
# #         # Get the title and content from the request
# #         data = request.json
# #         title = data.get('title', '')
# #         content = data.get('content', '')
        
# #         if not title or not content:
# #             return jsonify({'success': False, 'error': 'Title and content are required.'}), 400

# #         # Prepare headers and payload for WordPress API request
# #         headers = {
# #             "Authorization": f"Bearer {WORDPRESS_API_TOKEN}",
# #             "Content-Type": "application/json"
# #         }

# #         payload = {
# #             "title": title,
# #             "content": content,
# #             "status": "publish"
# #         }

# #         # Send POST request to WordPress REST API
# #         response = requests.post(WORDPRESS_API_URL, headers=headers, json=payload)

# #         # Handle response
# #         if response.status_code == 201:
# #             return jsonify({'success': True, 'message': 'Content published successfully.'})
        
# #         return jsonify({'success': False, 'error': response.text}), response.status_code

# #     except Exception as e:
# #         return jsonify({'success': False, 'error': str(e)}), 500





