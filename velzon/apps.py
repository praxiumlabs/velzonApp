# velzon/apps.py 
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
# Assuming .models contains your Website, Dashboard models and db object
from .models import Website, db # Removed Dashboard import as it wasn't used here
from werkzeug.utils import secure_filename

# Google API Client Libraries (assuming they are needed for indexing)
from google.oauth2 import service_account
from googleapiclient.discovery import build

# --- Blueprint Definition ---
# Define the blueprint. Register it with url_prefix='/apps' in your main app if desired.
apps = Blueprint('apps', __name__, template_folder='templates', static_folder='static')

# --- Constants (Example - Keep constants from Bulk Editor code if using it) ---
# MAX_H1_TAGS = 5
# MAX_H2_TAGS = 15
# MAX_P_TAGS = 50
# UPLOAD_FOLDER = os.path.join(os.getcwd(), 'uploads')
# ALLOWED_EXTENSIONS = {'csv'}
# MAX_CONTENT_LENGTH = 16 * 1024 * 1024
# os.makedirs(UPLOAD_FOLDER, exist_ok=True)
# bulk_edit_sessions = {} # Keep this if using the bulk editor

# --- Helper Functions ---

def extract_domain(url):
    """Extracts the domain (with scheme and trailing slash) from a URL."""
    try:
        parsed_url = urlparse(url)
        if not parsed_url.scheme or not parsed_url.netloc: return None
        return f"{parsed_url.scheme}://{parsed_url.netloc}/"
    except Exception: return None

# --- Single Page Editor Routes ---

# Removed '/apps' prefix - register blueprint with prefix if needed
@apps.route('/single-page-editor')
@login_required
def single_page_editor():
    websites = Website.query.filter_by(user_id=current_user.id).all()
    # Ensure this template exists in templates/dashboards/
    return render_template('dashboards/single-page-editor.html', websites=websites)

# This route fetches content for the Single Page Editor
@apps.route('/fetch-content', methods=['POST'])
@login_required
def fetch_content():
    data = request.get_json()
    url = data.get('url')
    website_id = data.get('website_id') # Use website ID to get base URL and auth

    if not url or not website_id:
        return jsonify({'error': 'URL and Website ID are required'}), 400

    website = Website.query.get(website_id)
    if not website or website.user_id != current_user.id:
         return jsonify({'error': 'Website not found or not authorized'}), 404

    website_base_url = website.website_url
    user_id = current_user.id # Get user ID for the robust function

    try:
        # Call the ROBUST get_wordpress_content function
        post_data = get_wordpress_content(url, website_base_url, user_id) # Pass user_id

        if post_data:
            post_id_fetched = post_data.get('id') # Get post ID
            title = post_data.get('title', {}).get('rendered', '')
            content = post_data.get('content', {}).get('rendered', '')
            yoast_head = post_data.get('yoast_head', '') # Still fetch yoast_head if needed for parsing description
            yoast_json = post_data.get('yoast_head_json', {}) # Fetch yoast_json too

            # Extract description (prefer yoast_json, fallback to parsing yoast_head)
            description = yoast_json.get('description', '')
            if not description and yoast_head:
                 try:
                     soup_head = BeautifulSoup(yoast_head, 'html.parser')
                     # Try common meta description tags
                     desc_tag = soup_head.find('meta', attrs={'name': 'description'}) \
                                or soup_head.find('meta', property='og:description') \
                                or soup_head.find('meta', attrs={'name': 'twitter:description'})
                     if desc_tag:
                         description = desc_tag.get('content', '')
                 except Exception as parse_err:
                     print(f"Error parsing yoast_head for description: {parse_err}")
                     description = "[Error parsing description]"

            # Extract headers and paragraphs
            headers = {}
            if content:
                soup = BeautifulSoup(content, 'html.parser')
                for tag_name in ['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p']:
                    elements = soup.find_all(tag_name)
                    # Store as list for each tag type to preserve order if needed later
                    headers[tag_name] = [el.text.strip() for el in elements]

                # Example: Extract image alts (consider if needed)
                # images = soup.find_all('img')
                # img_alts = [img.get('alt', '') for img in images]
                # headers['img_alts'] = img_alts # Store separately

            return jsonify({
                'post_id': post_id_fetched, # Return post ID
                'title': title,
                'headers': headers, # Contains lists like headers['h1'], headers['p']
                'description': description
                })
        else:
            return jsonify({'error': 'Content not found'}), 404
    except ValueError as e:
        # Catch errors from get_wordpress_content (e.g., website not found)
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        print(f"Error in fetch_content for {url}: {e}")
        traceback.print_exc()
        return jsonify({'error': 'Failed to fetch content due to an unexpected error.'}), 500

# This route updates content for the Single Page Editor
@apps.route('/update-content', methods=['POST'])
@login_required
def update_content():
    data = request.get_json()
    url = data.get('url') # Keep URL for context if needed, but use post_id for update
    website_id = data.get('website_id')
    post_id = data.get('post_id') # Expect post_id from frontend
    edited_title = data.get('title')
    edited_description = data.get('description')
    # Assuming headers data comes back in a suitable format for reconstruction
    edited_headers_data = data.get('headers', {})

    if not website_id or not post_id:
        return jsonify({'error': 'Website ID and Post ID are required'}), 400

    website = Website.query.get(website_id)
    if not website or website.user_id != current_user.id:
        return jsonify({'error': 'Website not found or not authorized'}), 404

    website_base_url = website.website_url
    user_id = current_user.id

    try:
        # Re-fetch original content to get structure for reconstruction
        original_post_data = get_wordpress_content(url, website_base_url, user_id)
        if not original_post_data:
             return jsonify({'error': 'Original content not found, cannot update'}), 404
        # Verify fetched post_id matches the one sent from frontend
        if not original_post_data:
            return jsonify({'error': 'Original content not found, cannot update'}), 404
        # Verify fetched post_id matches the one sent from frontend (checking types)
        fetched_id = original_post_data.get('id')
        if fetched_id is None:
            # Handle case where the re-fetch surprisingly didn't return an ID
            print(f"DEBUG: Re-fetched post data for URL {url} is missing 'id' field.")
            return jsonify({'error': 'Failed to retrieve post ID during update verification'}), 500

        try:
            # Ensure both are integers before comparing
            if int(fetched_id) != int(post_id):
                # Optional: Add temporary debug prints if needed:
                # print(f"DEBUG: Mismatch! Fetched ID type: {type(fetched_id)}, value: {repr(fetched_id)}")
                # print(f"DEBUG: Mismatch! Frontend ID type: {type(post_id)}, value: {repr(post_id)}")
                return jsonify({'error': 'Post ID mismatch between request and fetched data (type mismatch suspected)'}), 400
        except (ValueError, TypeError) as e:
            # Handle cases where conversion to int fails (e.g., post_id was not a number)
            print(f"DEBUG: Error converting IDs to int for comparison: {e}")
            print(f"DEBUG: Fetched ID: {repr(fetched_id)}, Frontend ID: {repr(post_id)}")
            return jsonify({'error': f'Invalid Post ID format during comparison: {e}'}), 400

        original_html_content = original_post_data.get('content', {}).get('rendered', '')
        soup = BeautifulSoup(original_html_content, 'html.parser')

        # --- Reconstruct Content ---
        # This part needs careful implementation based on how edited_headers_data is structured.
        # Example: Assuming edited_headers_data['h1'] is a list of edited h1 texts, etc.
        content_changed = False
        for tag_name in ['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p']:
            elements = soup.find_all(tag_name)
            edited_texts = edited_headers_data.get(tag_name, []) # Get list of edited texts
            for i, tag in enumerate(elements):
                if i < len(edited_texts): # Check if edited text exists for this tag
                    original_text = tag.get_text(strip=True)
                    edited_text = edited_texts[i]
                    if original_text != edited_text:
                        tag.string = edited_text # Replace text content
                        content_changed = True
                # else: Decide what to do if edited data has fewer tags than original

        reconstructed_html_content = str(soup)

        # --- Prepare Payload ---
        payload = {}
        # Only include fields if they are intended to be updated
        if edited_title is not None: # Check if title was sent
             payload['title'] = edited_title
        if content_changed: # Only update content if tags were actually modified
             payload['content'] = reconstructed_html_content
        if edited_description is not None: # Check if description was sent
             # *** Updating Yoast meta description - VERIFY THIS KEY & METHOD ***
             # Using the 'meta' field is generally preferred if possible
             payload['meta'] = {'_yoast_wpseo_metadesc': edited_description}
             # Alternatively, update yoast_head_json if your WP setup supports it directly
             # payload['yoast_head_json'] = { 'description': edited_description, ... other fields ... }

        if not payload:
             return jsonify({'message': 'No changes detected to update.'}), 200 # Or 304 Not Modified?

        # --- Call Update Function ---
        # Use the robust update function, passing the website object
        if update_wordpress_content_by_id(post_id, payload, website):
            return jsonify({'message': 'Content updated successfully'})
        else:
            return jsonify({'error': 'Failed to update content via API'}), 500

    except ValueError as e:
        return jsonify({'error': str(e)}), 400 # Catch errors from get_wordpress_content etc.
    except Exception as e:
        print(f"Error in update_content for post {post_id}: {e}")
        traceback.print_exc()
        return jsonify({'error': 'Failed to update content due to an unexpected error.'}), 500


# --- Manage Websites Routes --- (Removed '/apps' prefix)

@apps.route('/manage-websites')
@login_required
def manage_websites():
    websites = Website.query.filter_by(user_id=current_user.id).all()
    # Ensure this template exists in templates/dashboards/
    return render_template('dashboards/manage-websites.html', websites=websites)

@apps.route('/add-website', methods=['POST'])
@login_required
def add_website():
    website_name = request.form.get('website_name')
    website_url = request.form.get('website_url')
    api_key = request.form.get('api_key')
    description = request.form.get('description')

    if not website_name or not website_url or not api_key:
        flash('Website Name, URL, and API Key are required.', 'error')
        return redirect(url_for('apps.manage_websites')) # Use correct endpoint name

    normalized_url = extract_domain(website_url)
    if not normalized_url:
        flash('Invalid Website URL format.', 'error')
        return redirect(url_for('apps.manage_websites'))

    # Check if website with this URL already exists for the user
    existing = Website.query.filter_by(user_id=current_user.id, website_url=normalized_url).first()
    if existing:
        flash(f'A website with the URL {normalized_url} already exists.', 'warning')
        return redirect(url_for('apps.manage_websites'))

    new_website = Website(
        user_id=current_user.id,
        website_name=website_name,
        website_url=normalized_url,
        api_key=api_key, # Consider encrypting API keys at rest
        description=description
    )
    db.session.add(new_website)
    try:
        db.session.commit()
        flash(f'Website "{website_name}" added successfully.', 'success')
    except Exception as e:
        db.session.rollback()
        print(f"Error adding website: {e}")
        flash('Error adding website to database.', 'error')

    return redirect(url_for('apps.manage_websites'))

@apps.route('/delete-website/<int:website_id>', methods=['POST'])
@login_required
def delete_website(website_id):
    # Use get_or_404 for simpler checking, ensuring user ownership
    website = Website.query.filter_by(id=website_id, user_id=current_user.id).first_or_404()
    try:
        db.session.delete(website)
        db.session.commit()
        # Consider deleting associated upload files if desired
        return jsonify({'success': True, 'message': 'Website deleted successfully'})
    except Exception as e:
        db.session.rollback()
        print(f"Error deleting website {website_id}: {e}")
        return jsonify({'success': False, 'message': 'Error deleting website'}), 500

# --- Removed Redundant CSV Upload Routes ---
# Routes /upload-csv and /process-uploaded-csv were removed as they conflict
# with the /bulk-page-editor workflow. Keep only one bulk mechanism.
# The clear_user_uploads_folder function might still be useful elsewhere or adapted.

# --- Removed Redundant fetch_contents route ---
# Route /fetch-contents seems redundant given the single /fetch-content route

# --- Removed duplicate get_indexing_service definition ---

# --- Google Indexing API Routes --- (Removed '/apps' prefix)

# Define this only once
def get_indexing_service(service_account_key_json):
    """Builds and returns the Google Indexing API service object."""
    if not service_account_key_json:
        print("Error: Service account key JSON is missing.")
        return None
    try:
        # Attempt to load JSON string
        key_info = json.loads(service_account_key_json)
        creds = service_account.Credentials.from_service_account_info(key_info, scopes=['https://www.googleapis.com/auth/indexing'])
        service = build('indexing', 'v3', credentials=creds)
        return service
    except json.JSONDecodeError as json_err:
         print(f"Error decoding service account key JSON: {json_err}")
         return None
    except Exception as e:
        print(f"Error creating indexing service: {e}")
        traceback.print_exc()
        return None

@apps.route('/api-index')
@login_required
def api_index_page():
    websites = Website.query.filter_by(user_id=current_user.id).all()
    # Ensure this template exists in templates/dashboards/
    return render_template('dashboards/api-index.html', websites=websites)

@apps.route('/api-index-settings', methods=['GET', 'POST'])
@login_required
def api_index_settings_page():
    websites = Website.query.filter_by(user_id=current_user.id).all()
    if request.method == 'POST':
        settings_message = None
        settings_success = False
        try:
            for website in websites:
                key_name = f"service_account_key_{website.id}"
                api_key_content = request.form.get(key_name)
                # Basic validation: Check if it looks like JSON
                if api_key_content and api_key_content.strip().startswith('{') and api_key_content.strip().endswith('}'):
                     # Test if key is valid JSON before saving (optional but recommended)
                     try:
                         json.loads(api_key_content)
                         website.indexing_api_key = api_key_content
                     except json.JSONDecodeError:
                         flash(f'Invalid JSON format for {website.website_name}. Key not saved.', 'error')
                         # Continue to next website or handle error differently
                         continue
                elif not api_key_content:
                     website.indexing_api_key = None # Allow clearing the key
                else:
                     flash(f'Invalid format for {website.website_name}. Key should be JSON. Key not saved.', 'error')
                     continue

            db.session.commit()
            settings_message = "Indexing API settings saved successfully."
            settings_success = True
            flash(settings_message, 'success')
        except Exception as e:
             db.session.rollback()
             print(f"Error saving indexing settings: {e}")
             flash("Error saving indexing settings.", 'error')
             settings_message = "Error saving settings."
             settings_success = False
        # Fetch websites again in case of commit errors or partial saves
        websites = Website.query.filter_by(user_id=current_user.id).all()
        # Ensure this template exists in templates/dashboards/
        return render_template('dashboards/api-index-settings.html', websites=websites, settings_message=settings_message, settings_success=settings_success)

    # GET Request
    # Ensure this template exists in templates/dashboards/
    return render_template('dashboards/api-index-settings.html', websites=websites, settings_message=None, settings_success=None)


@apps.route('/api/index/submit', methods=['POST'])
@login_required
def submit_indexing_request():
    data = request.get_json()
    website_id = data.get('website_id')
    url = data.get('url')
    action = data.get('action') # Should be 'URL_UPDATED' or 'URL_DELETED'

    if not website_id or not url or not action:
        return jsonify({'error': 'Website ID, URL, and Action are required'}), 400

    website = Website.query.get(website_id)
    if not website or website.user_id != current_user.id:
        return jsonify({'error': 'Website not found or not authorized'}), 404

    if not website.indexing_api_key:
        return jsonify({'error': f'Indexing API key not configured for {website.website_name}'}), 400

    service = get_indexing_service(website.indexing_api_key)
    if not service:
        return jsonify({'error': 'Failed to initialize Google Indexing API service. Check key format.'}), 500

    if action not in ['URL_UPDATED', 'URL_DELETED']:
         return jsonify({'error': f'Invalid action: {action}'}), 400

    try:
        request_body = {'url': url, 'type': action}
        print(f"Submitting to Indexing API: {request_body}")
        response = service.urlNotifications().publish(body=request_body).execute()
        print(f"Indexing API Response: {response}")
        return jsonify({'message': f'Successfully submitted "{url}" for action {action}. Response: {response}'})

    except Exception as e:
        print(f"Error submitting indexing request for {url}: {e}")
        # Attempt to parse Google API error details if possible
        error_details = str(e)
        if hasattr(e, 'content'):
            try:
                error_data = json.loads(e.content)
                error_details = error_data.get('error', {}).get('message', str(e))
            except:
                pass # Keep original error string if parsing fails
        return jsonify({'error': f'Failed to submit indexing request: {error_details}'}), 500


@apps.route('/api-index/bulk') # Removed '/apps' prefix
@login_required
def api_bulk_index_page():
    websites = Website.query.filter_by(user_id=current_user.id).all()
    # Ensure this template exists in templates/dashboards/
    return render_template('dashboards/api-index-bulk.html', websites=websites)

# Callback for batch requests (optional, useful for logging results)
def batch_callback(request_id, response, exception):
    """Callback function for batch requests."""
    url = request_id # Assuming request_id is set to the URL
    if exception:
        # Handle error - maybe update a status dictionary
        print(f"Error for URL {url}: {exception}")
        # Attempt to parse Google API error details
        error_details = str(exception)
        if hasattr(exception, 'content'):
             try:
                 error_data = json.loads(exception.content)
                 error_details = error_data.get('error', {}).get('message', str(exception))
             except: pass
        # Store error status for this URL (needs a mechanism to pass results back)
    else:
        # Handle success
        print(f"Success for URL {url}: {response}")
        # Store success status for this URL

@apps.route('/api/index/submit/bulk', methods=['POST'])
@login_required
def submit_bulk_indexing_request():
    data = request.get_json()
    website_id = data.get('website_id')
    urls = data.get('urls') # Expecting a list of URLs
    action = data.get('action') # 'URL_UPDATED' or 'URL_DELETED'

    if not website_id or not isinstance(urls, list) or not urls or not action:
        return jsonify({'error': 'Website ID, a non-empty list of URLs, and Action are required'}), 400

    website = Website.query.get(website_id)
    if not website or website.user_id != current_user.id:
        return jsonify({'error': 'Website not found or not authorized'}), 404

    if not website.indexing_api_key:
        return jsonify({'error': f'Indexing API key not configured for {website.website_name}'}), 400

    service = get_indexing_service(website.indexing_api_key)
    if not service:
        return jsonify({'error': 'Failed to initialize Google Indexing API service. Check key format.'}), 500

    if action not in ['URL_UPDATED', 'URL_DELETED']:
         return jsonify({'error': f'Invalid action: {action}'}), 400

    # Using batch requests is more complex for providing immediate detailed feedback per URL
    # Simple sequential submission might be easier for user feedback, despite being slower.
    # Let's implement sequential submission for clearer feedback per URL.

    results = {}
    success_count = 0
    fail_count = 0

    print(f"Starting bulk submission for {len(urls)} URLs, action: {action}")
    for url in urls:
        if not url or not isinstance(url, str):
             results[url or f"Invalid URL {fail_count+1}"] = {'status': 'error', 'detail': 'Invalid URL format'}
             fail_count += 1
             continue
        try:
            request_body = {'url': url, 'type': action}
            response = service.urlNotifications().publish(body=request_body).execute()
            results[url] = {'status': 'success', 'detail': response}
            success_count += 1
            print(f" - Success for {url}")
        except Exception as e:
            print(f" - Error for {url}: {e}")
            error_details = str(e)
            if hasattr(e, 'content'):
                try:
                    error_data = json.loads(e.content)
                    error_details = error_data.get('error', {}).get('message', str(e))
                except: pass
            results[url] = {'status': 'error', 'detail': error_details}
            fail_count += 1

    print(f"Finished bulk submission: Success={success_count}, Failed={fail_count}")
    return jsonify({
        'message': f'Bulk submission process completed. Success: {success_count}, Failed: {fail_count}.',
        'results': results # Dictionary with URL -> {status, detail}
        })


# --- Static File Route (If needed and not handled by web server in production) ---
@apps.route('/static/<path:filename>')
def serve_static(filename):
     # Ensure the static folder is correctly configured for the blueprint or app
     static_folder = apps.static_folder # Or current_app.static_folder
     return send_from_directory(static_folder, filename)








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

