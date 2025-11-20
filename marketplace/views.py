# marketplace/views.py
import os
import io
import zipfile
import base64
import mimetypes
import shutil
from urllib.parse import unquote
from django.conf import settings
from django.shortcuts import render, get_object_or_404, redirect
from django.http import (
    FileResponse, HttpResponseForbidden, HttpResponse, JsonResponse, Http404
)
from django.contrib.auth.decorators import login_required
from django.template.loader import render_to_string
from django.utils.text import slugify
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt
from django.urls import reverse

# Models & forms
from .models import Template, Purchase, UserTemplate
from .forms import UploadTemplateForm, EditFileForm

# Try to import UserProduct if present; otherwise fallback
try:
    from .models import UserProduct  # optional model
except Exception:
    UserProduct = None

# Razorpay client (ensure settings.RAZORPAY_KEY_ID/SECRET exist)
try:
    import razorpay
    razorpay_client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
except Exception:
    razorpay_client = None

    from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.contrib import messages
from django.http import HttpResponse
from .models import Template, Purchase

from django.contrib.auth.models import User
from django.shortcuts import render, redirect
from django.contrib import messages

from django.contrib.auth.models import User
from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout

# Registration view
def register(request):
    if request.method == 'POST':
        username = request.POST['username']
        password = request.POST['password']
        email = request.POST['email']

        # Optional: Check if username already exists
        if User.objects.filter(username=username).exists():
            messages.error(request, 'Username already taken.')
            return redirect('marketplace:register')  # use namespace

        User.objects.create_user(username=username, password=password, email=email)
        messages.success(request, 'Account created successfully!')
        return redirect('marketplace:login')  # use namespace

    return render(request, 'marketplace/register.html')


# Login view
def user_login(request):
    if request.method == 'POST':
        username = request.POST['username']
        password = request.POST['password']

        user = authenticate(request, username=username, password=password)
        if user:
            login(request, user)
            next_url = request.GET.get('next')
            return redirect(next_url or 'marketplace:template_list')
        messages.error(request, 'Invalid credentials')
        return redirect('marketplace:login')  # use namespace

    return render(request, 'marketplace/login.html')


# Logout view
def user_logout(request):
    logout(request)
    return redirect('marketplace:template_list')



# --- Template Views ---
def template_list(request):
    templates = Template.objects.all()
    return render(request, 'marketplace/template_list.html', {'templates': templates})

def template_detail(request, slug):
    tpl = get_object_or_404(Template, slug=slug)
    purchased = False
    if request.user.is_authenticated:
        purchased = Purchase.objects.filter(user=request.user, template=tpl, paid=True).exists()
    return render(request, 'marketplace/template_detail.html', {
        "template": tpl,
        "purchased": purchased,
    })



# -----------------------------
# Helper utilities
# -----------------------------
def safe_extract_zip(zip_path, extract_to):
    """
    Safely extract a zip file to extract_to directory.
    Prevents path traversal and ignores __MACOSX entries.
    """
    os.makedirs(extract_to, exist_ok=True)
    with zipfile.ZipFile(zip_path, 'r') as zf:
        for member in zf.infolist():
            member_name = member.filename
            # Skip absolute paths or parent refs
            if member_name.startswith('/') or '..' in member_name.replace('\\', '/'):
                print("Skipping suspicious zip entry:", member_name)
                continue
            # Skip macOS metadata
            if member_name.startswith('__MACOSX') or '/__MACOSX' in member_name:
                continue
            # Normalize target path
            target_path = os.path.normpath(os.path.join(extract_to, member_name))
            if not target_path.startswith(os.path.normpath(extract_to)):
                print("Skipping escaping entry:", member_name)
                continue
            # Create containing dir if needed
            base_dir = os.path.dirname(target_path)
            if base_dir and not os.path.exists(base_dir):
                os.makedirs(base_dir, exist_ok=True)
            try:
                zf.extract(member, extract_to)
            except Exception as e:
                print("Failed to extract", member_name, e)
    # Remove possible __MACOSX dir leftover
    mac = os.path.join(extract_to, '__MACOSX')
    if os.path.exists(mac):
        shutil.rmtree(mac, ignore_errors=True)


def find_first_html(base_dir):
    for root, dirs, files in os.walk(base_dir):
        for f in files:
            if f.lower().endswith('.html'):
                return os.path.relpath(os.path.join(root, f), base_dir)
    return None


def rewrite_asset_paths_in_html(html_text, published_base_url):
    """
    Heuristic: replace relative src/href values not starting with http/data/ or / with published_base_url.
    Note: For robust HTML parsing consider BeautifulSoup. This is ok for typical templates.
    """
    import re
    def repl(m):
        attr = m.group(1)
        path = m.group(2).strip()
        # ignore absolute or data urls
        if path.startswith('http') or path.startswith('//') or path.startswith('/') or path.startswith('data:'):
            return m.group(0)
        # join base url
        newp = published_base_url + path
        return f'{attr}="{newp}"'
    return re.sub(r'(src|href)=["\']([^"\']+)["\']', repl, html_text, flags=re.IGNORECASE)


def zip_dir_to_bytesio(folder_path, replace_dict=None):
    """
    Zip a folder and return BytesIO. Optionally replace placeholders in HTML files.
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(folder_path):
            for fn in files:
                full = os.path.join(root, fn)
                arc = os.path.relpath(full, folder_path)
                if fn.lower().endswith('.html') and replace_dict:
                    try:
                        with open(full, 'r', encoding='utf-8', errors='ignore') as fh:
                            content = fh.read()
                        for k, v in replace_dict.items():
                            content = content.replace(f"{{{{ {k} }}}}", v)
                        zf.writestr(arc, content)
                    except Exception:
                        # fallback to writing raw if replacement fails
                        zf.write(full, arc)
                else:
                    zf.write(full, arc)
    buf.seek(0)
    return buf


# -----------------------------
# Public views: list, detail, preview
# -----------------------------
def template_list(request):
    templates = Template.objects.all()
    return render(request, 'marketplace/template_list.html', {'templates': templates})


def template_detail(request, slug):
    tpl = get_object_or_404(Template, slug=slug)
    purchased = False
    if request.user.is_authenticated:
        purchased = Purchase.objects.filter(user=request.user, template=tpl, paid=True).exists()
    return render(request, 'marketplace/template_detail.html', {
        "template": tpl,
        "purchased": purchased,
    })


# def preview_template(request, slug):
#     template_obj = get_object_or_404(Template, slug=slug)
#     template_path = f"marketplace/themes/{template_obj.folder_name}/index.html"

#     context = {
#         "template": template_obj,
#         "is_preview": True,
#     }

#     # Load products only for E-Commerce themes
#     if template_obj.category == "ecommerce":
#         from marketplace.models import UserProduct
#         products = UserProduct.objects.filter(user=request.user)
#         context["products"] = products

#     # Load food items only for Restaurant themes
#     if template_obj.category == "restaurant":
#         from marketplace.models import MenuItem
#         menu = MenuItem.objects.filter(user=request.user)
#         context["menu_items"] = menu

#     return render(request, template_path, context)


def preview_template(request, slug):
    """
    Render theme index (preview). Uses marketplace/templates/marketplace/themes/<folder>/index.html
    """
    template_obj = get_object_or_404(Template, slug=slug)
    template_path = f'marketplace/themes/{template_obj.folder_name}/index.html'
    context = {
        'template': template_obj,
        'is_preview': True,
    }
    return render(request, template_path, context)


def preview_template_fullscreen(request, slug):
    template_obj = get_object_or_404(Template, slug=slug)
    template_path = f'marketplace/themes/{template_obj.folder_name}/index.html'
    context = {
        'template': template_obj,
        'is_preview': True,
        'is_fullscreen': True,
    }
    return render(request, template_path, context)


# -----------------------------
# Razorpay helpers (create order & verify)
# -----------------------------
@login_required
def create_razorpay_order(request, template_id):
    tpl = get_object_or_404(Template, id=template_id)
    amount = int(tpl.price * 100)  # paise
    if not razorpay_client:
        return JsonResponse({"error": "Razorpay not configured"}, status=500)
    order = razorpay_client.order.create({
        "amount": amount,
        "currency": "INR",
        "receipt": f"receipt_{tpl.id}",
        "payment_capture": 1
    })
    return JsonResponse({
        "order_id": order["id"],
        "key": settings.RAZORPAY_KEY_ID,
        "amount": amount,
        "template_id": tpl.id,
        "template_name": tpl.name,
    })


@csrf_exempt
@require_http_methods(["POST"])
def verify_payment(request):
    data = request.POST
    required_fields = ["razorpay_order_id", "razorpay_payment_id", "razorpay_signature", "template_id"]
    if any(f not in data for f in required_fields):
        return JsonResponse({"status": "missing_fields"}, status=400)
    if not razorpay_client:
        return JsonResponse({"status": "rzp_not_configured"}, status=500)
    try:
        razorpay_client.utility.verify_payment_signature({
            "razorpay_order_id": data["razorpay_order_id"],
            "razorpay_payment_id": data["razorpay_payment_id"],
            "razorpay_signature": data["razorpay_signature"],
        })
        tpl = Template.objects.get(id=data["template_id"])
        purchase, created = Purchase.objects.get_or_create(user=request.user, template=tpl)
        purchase.paid = True
        purchase.purchased_at = timezone.now()
        purchase.save()
        return JsonResponse({"status": "success"})
    except Exception as e:
        print("Razorpay verification failed:", e)
        return JsonResponse({"status": "failure"}, status=400)
    

from django.shortcuts import get_object_or_404
from django.http import HttpResponse, HttpResponseForbidden, Http404
from django.template.loader import render_to_string
from django.utils.text import slugify
import io, os, zipfile, base64

@login_required
def download_template(request, template_id):
    tpl = get_object_or_404(Template, id=template_id)

    # Require purchase
    if not Purchase.objects.filter(user=request.user, template=tpl, paid=True).exists():
        return HttpResponseForbidden("Purchase required.")

    # Always generate ZIP for download
    import io, zipfile, os
    from django.template.loader import render_to_string
    from django.utils.text import slugify

    # Render index.html
    template_path = f"marketplace/themes/{tpl.folder_name}/index.html"
    rendered_html = render_to_string(template_path, {"template": tpl, "is_preview": False})

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("index.html", rendered_html)

        # Include static assets
        static_src = os.path.join(settings.BASE_DIR, "static", "marketplace", tpl.folder_name)
        if os.path.isdir(static_src):
            for root, dirs, files in os.walk(static_src):
                for f in files:
                    full = os.path.join(root, f)
                    rel = os.path.relpath(full, static_src)
                    zf.write(full, os.path.join("assets", rel))

    zip_buf.seek(0)
    filename = f"{slugify(tpl.name)}_{request.user.username}.zip"
    response = HttpResponse(zip_buf.getvalue(), content_type="application/zip")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


# @login_required
# @csrf_exempt
# def download_template(request, template_id):
#     tpl = get_object_or_404(Template, id=template_id)

#     # Require purchase
#     if not Purchase.objects.filter(user=request.user, template=tpl, paid=True).exists():
#         return HttpResponseForbidden("Purchase required to download.")

#     # GET request: Show preview in browser
#     if request.method == "GET":
#         return render(
#             request,
#             f"marketplace/themes/{tpl.folder_name}/index.html",
#             {"template": tpl, "is_preview": True},
#         )

#     # POST request: generate ZIP
#     if request.method == "POST":
#         import json
#         try:
#             payload = json.loads(request.body.decode("utf-8"))
#         except:
#             payload = {}

#         products = payload.get("products", [])

#         # Render index.html with editable products
#         template_path = f"marketplace/themes/{tpl.folder_name}/index.html"
#         context = {
#             "template": tpl,
#             "is_preview": False,
#             "products_for_export": products,
#         }
#         rendered_html = render_to_string(template_path, context)

#         # Build ZIP
#         zip_buf = io.BytesIO()
#         with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
#             # Add index.html
#             zf.writestr("index.html", rendered_html)

#             # Add static assets
#             static_src = os.path.join(
#                 settings.BASE_DIR, "static", "marketplace", tpl.folder_name
#             )
#             if os.path.isdir(static_src):
#                 for root, dirs, files in os.walk(static_src):
#                     for f in files:
#                         full = os.path.join(root, f)
#                         rel = os.path.relpath(full, static_src)
#                         zf.write(full, os.path.join("assets", rel))

#             # Add images from products (base64)
#             for prod in products:
#                 img_data = prod.get("image_data")
#                 fname = prod.get("filename") or f"{slugify(prod.get('name','item'))}.png"
#                 if img_data and img_data.startswith("data:"):
#                     try:
#                         header, b64 = img_data.split(",", 1)
#                         blob = base64.b64decode(b64)
#                         zf.writestr(os.path.join("assets", "images", fname), blob)
#                     except Exception as e:
#                         print("Failed to decode image for", fname, e)

#         zip_buf.seek(0)
#         filename = f"{slugify(tpl.name)}_{request.user.username}.zip"
#         response = HttpResponse(zip_buf.getvalue(), content_type="application/zip")
#         response["Content-Disposition"] = f'attachment; filename="{filename}"'
#         return response



from django.shortcuts import get_object_or_404, render
from django.http import HttpResponse, HttpResponseForbidden
from django.contrib.auth.decorators import login_required
from django.views.decorators.csrf import csrf_exempt
# -----------------------------
# Dashboard: download → upload → extract → edit → save → publish
# -----------------------------
@login_required
def template_dashboard(request, template_id):
    tpl = get_object_or_404(Template, id=template_id)
    purchase = Purchase.objects.filter(user=request.user, template=tpl, paid=True).first()
    if not purchase:
        return HttpResponseForbidden("Purchase required.")
    user_tpl, _ = UserTemplate.objects.get_or_create(user=request.user, template=tpl)

    if UserProduct:
        user_products = UserProduct.objects.filter(user_template=user_tpl)
    else:
        user_products = []

    return render(request, 'marketplace/dashboard.html', {
        'template': tpl,
        'user_tpl': user_tpl,
        'user_products': user_products
    })


@login_required
def upload_template_view(request, template_id):
    tpl = get_object_or_404(Template, id=template_id)
    if request.method == 'POST':
        form = UploadTemplateForm(request.POST, request.FILES)
        if form.is_valid():
            ut, _ = UserTemplate.objects.get_or_create(user=request.user, template=tpl)
            uploaded = form.cleaned_data.get('uploaded_zip')
            if uploaded:
                ut.uploaded_zip = uploaded
                ut.save()

                extract_dir = ut.get_extract_dir()
                # clear existing
                if os.path.exists(extract_dir):
                    shutil.rmtree(extract_dir)
                os.makedirs(extract_dir, exist_ok=True)

                safe_extract_zip(ut.uploaded_zip.path, extract_dir)
                ut.extracted_path = extract_dir
                ut.published = False
                ut.save()
                return redirect('marketplace:edit_uploaded_template', ut_id=ut.id)
    else:
        form = UploadTemplateForm()
    return render(request, 'marketplace/upload.html', {'form': form, 'template': tpl})


@login_required
def edit_uploaded_template(request, ut_id):
    ut = get_object_or_404(UserTemplate, id=ut_id, user=request.user)
    base = ut.get_extract_dir()
    if not os.path.exists(base):
        raise Http404("Template not extracted yet.")

    # list editable files
    file_list = []
    for root, dirs, files in os.walk(base):
        for f in files:
            if f.lower().endswith(('.html', '.css', '.js', '.json', '.txt')):
                full = os.path.join(root, f)
                rel = os.path.relpath(full, base)
                file_list.append(rel)

    file_to_open = request.GET.get('file') or find_first_html(base) or (file_list[0] if file_list else None)
    file_content = ''
    if file_to_open:
        open_path = os.path.join(base, file_to_open)
        if os.path.exists(open_path):
            with open(open_path, 'r', encoding='utf-8', errors='ignore') as fh:
                file_content = fh.read()

    preview_index = ut.get_preview_index()
    preview_rel = None
    if preview_index:
        preview_rel = os.path.relpath(preview_index, base)

    return render(request, 'marketplace/editor.html', {
        'ut': ut,
        'file_list': sorted(file_list),
        'file_to_open': file_to_open,
        'file_content': file_content,
        'preview_rel': preview_rel,
    })


@login_required
@require_http_methods(["POST"])
def save_file_view(request, ut_id):
    ut = get_object_or_404(UserTemplate, id=ut_id, user=request.user)
    path = request.POST.get('path')
    content = request.POST.get('content', '')
    base = ut.get_extract_dir()
    full = os.path.normpath(os.path.join(base, path))
    if not full.startswith(os.path.normpath(base)):
        return JsonResponse({'status': 'error', 'msg': 'Invalid path'}, status=400)
    with open(full, 'w', encoding='utf-8') as fh:
        fh.write(content)
    # optional: update timestamp / regenerated preview
    ut.updated_at = timezone.now()
    ut.save()
    return JsonResponse({'status': 'ok'})

# marketplace/views.py
import os
import zipfile
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.urls import reverse
from .models import Template

@login_required
def publish_user_template(request, template_id):
    # Get template and check ownership
    tpl = get_object_or_404(Template, id=template_id, owner=request.user)

    # Template folder path (the editable files)
    template_folder = os.path.join(settings.MEDIA_ROOT, 'user_templates', str(tpl.id))
    if not os.path.exists(template_folder):
        # Folder doesn't exist
        return HttpResponseRedirect(reverse('marketplace:template_detail', args=[tpl.slug]))

    # Path to save published ZIP
    zip_folder = os.path.join(settings.MEDIA_ROOT, 'published_templates')
    os.makedirs(zip_folder, exist_ok=True)
    zip_filename = f'{tpl.slug}_published.zip'
    zip_path = os.path.join(zip_folder, zip_filename)

    # Create ZIP (overwrite if exists)
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
        for root, dirs, files in os.walk(template_folder):
            for file in files:
                full_path = os.path.join(root, file)
                # Arcname makes the ZIP relative, so structure is clean
                arcname = os.path.relpath(full_path, template_folder)
                zipf.write(full_path, arcname)

    # Save ZIP path to template model for customer download
    tpl.published_zip_url = f'user_templates/published_templates/{zip_filename}'
    tpl.save()

    return HttpResponseRedirect(reverse('marketplace:template_detail', args=[tpl.slug]))



@login_required
def preview_file(request, ut_id, relpath):
    """
    Securely serve extracted template files for preview iframe.
    URL pattern: preview_file/<ut_id>/<path:relpath>/
    """
    ut = get_object_or_404(UserTemplate, id=ut_id, user=request.user)
    base = ut.get_extract_dir()
    relpath = unquote(relpath)
    full = os.path.normpath(os.path.join(base, relpath))
    if not full.startswith(os.path.normpath(base)):
        raise Http404("Invalid file path")
    if not os.path.exists(full):
        raise Http404("File not found")
    content_type, _ = mimetypes.guess_type(full)
    if content_type is None:
        content_type = 'application/octet-stream'
    return FileResponse(open(full, 'rb'), content_type=content_type)


# -----------------------------
# Optional: small helper to download published zip directly (for admins/users)
# -----------------------------
@login_required
def download_published_zip(request, ut_id):
    zip_path = os.path.join(settings.MEDIA_ROOT, 'published', f'user_template_{ut_id}.zip')
    if not os.path.exists(zip_path):
        raise Http404("File not found")
    response = FileResponse(open(zip_path, 'rb'), content_type='application/zip')
    response['Content-Disposition'] = f'attachment; filename="user_template_{ut_id}.zip"'
    return response



# End of views.py

from django.shortcuts import redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from .models import Template

@login_required
def publish_template(request, template_id):
    tpl = get_object_or_404(Template, id=template_id)
    if request.user != tpl.owner:
        return redirect('marketplace:template_detail', slug=tpl.slug)

    tpl.is_published = True  # Make sure your Template model has this field
    tpl.save()
    return redirect('marketplace:template_detail', slug=tpl.slug)

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from .models import Template
import razorpay
from django.conf import settings

# Initialize Razorpay client
client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))

def create_order(request, template_id):
    template = Template.objects.get(id=template_id)
    amount = int(template.price * 100)  # Convert to paise

    # Create Razorpay order
    order = client.order.create({
        'amount': amount,
        'currency': 'INR',
        'payment_capture': '1'
    })

    data = {
        'key': settings.RAZORPAY_KEY_ID,
        'amount': amount,
        'order_id': order['id'],
        'template_name': template.name,
        'template_id': template.id
    }
    return JsonResponse(data)






