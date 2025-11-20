# marketplace/utils.py
import os
import zipfile
import shutil
import re

def safe_extract_zip(zip_path, extract_to):
    """
    Safely extract a zip file to extract_to directory.
    Prevents path traversal.
    """
    os.makedirs(extract_to, exist_ok=True)
    with zipfile.ZipFile(zip_path, 'r') as zf:
        for member in zf.infolist():
            # normalized path
            member_path = member.filename
            if os.path.isabs(member_path) or '..' in member_path.replace('\\','/'):
                # skip suspicious file
                continue
            # optional: skip __MACOSX or hidden files
            if member_path.startswith('__MACOSX') or member_path.startswith('.'):
                continue
            zf.extract(member, extract_to)
    # optionally: remove any __MACOSX directories
    macosx = os.path.join(extract_to, '__MACOSX')
    if os.path.exists(macosx):
        shutil.rmtree(macosx)

def find_first_html(base_dir):
    for root, dirs, files in os.walk(base_dir):
        for f in files:
            if f.lower().endswith('.html'):
                return os.path.relpath(os.path.join(root, f), base_dir)
    return None

def rewrite_asset_paths_in_html(html_text, assets_dir_relative, published_base_url):
    """
    Replace relative asset references like "assets/" or "./assets/" or "images/"
    with published_base_url + assets_dir_relative + '/...'
    This is a simple heuristic and can be enhanced (use BeautifulSoup for full parsing).
    """
    # replace src/href occurrences
    # a bit conservative regex: (src|href)=["'](?!https?:|/)([^"']+)["']
    def repl(m):
        attr = m.group(1)
        path = m.group(2)
        # if path already absolute url or starts with media/static, ignore
        if re.match(r'^(https?:|data:|/)', path):
            return m.group(0)
        # join published url
        new_path = published_base_url + path.lstrip('./')
        return f'{attr}="{new_path}"'
    return re.sub(r'(src|href)=["\']([^"\']+)["\']', repl, html_text, flags=re.IGNORECASE)

import io
import os
import zipfile

def zip_dir_to_bytesio(dir_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zipf:
        for root, dirs, files in os.walk(dir_path):
            for file in files:
                full_path = os.path.join(root, file)
                rel_path = os.path.relpath(full_path, dir_path)
                zipf.write(full_path, rel_path)
    buffer.seek(0)
    return buffer

