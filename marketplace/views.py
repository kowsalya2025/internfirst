# marketplace/views.py
import os
import io
import zipfile
import base64
import mimetypes
import shutil
import json
from urllib.parse import unquote

from django.conf import settings
from django.shortcuts import render, get_object_or_404, redirect, reverse
from django.http import (
    FileResponse, HttpResponseForbidden, HttpResponse, JsonResponse, Http404, HttpResponseRedirect
)
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt
from django.template.loader import render_to_string
from django.utils.text import slugify
from django.utils import timezone
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User

# Models & forms (assumed)
from .models import Template, Purchase, UserTemplate  # , UserProduct optional
from .forms import UploadTemplateForm, EditFileForm

# Optional model import (UserProduct might be absent)
try:
    from .models import UserProduct
except Exception:
    UserProduct = None

# Optional CartItem model note:
# If you don't have CartItem in models.py, add this model:
# class CartItem(models.Model):
#     user = models.ForeignKey(User, on_delete=models.CASCADE)
#     template = models.ForeignKey(Template, on_delete=models.CASCADE)
#     added_at = models.DateTimeField(auto_now_add=True)
#     class Meta:
#         unique_together = ('user', 'template')

try:
    import razorpay
    razorpay_client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
except Exception:
    razorpay_client = None

# -----------------------
# Authentication Views
# -----------------------
def register(request):
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '').strip()
        email = request.POST.get('email', '').strip()

        if not username or not password:
            messages.error(request, 'Username and password required.')
            return redirect('marketplace:register')

        if User.objects.filter(username=username).exists():
            messages.error(request, 'Username already taken.')
            return redirect('marketplace:register')

        User.objects.create_user(username=username, password=password, email=email)
        messages.success(request, 'Account created successfully.')
        return redirect('marketplace:login')

    return render(request, 'marketplace/register.html')


def user_login(request):
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '').strip()
        user = authenticate(request, username=username, password=password)
        if user:
            login(request, user)
            next_url = request.GET.get('next')
            return HttpResponseRedirect(next_url or reverse('marketplace:template_list'))
        messages.error(request, 'Invalid credentials.')
        return redirect('marketplace:login')

    return render(request, 'marketplace/login.html')


def user_logout(request):
    logout(request)
    return redirect('marketplace:template_list')


# -----------------------
# Template list / detail / preview
# -----------------------
def template_list(request):
    templates = Template.objects.all()
    return render(request, 'marketplace/template_list.html', {'templates': templates})


def template_detail(request, slug):
    tpl = get_object_or_404(Template, slug=slug)
    purchased = False
    if request.user.is_authenticated:
        purchased = Purchase.objects.filter(user=request.user, template=tpl, paid=True).exists()
    return render(request, 'marketplace/template_detail.html', {
        'template': tpl,
        'purchased': purchased,
    })


def preview_template(request, slug):
    tpl = get_object_or_404(Template, slug=slug)
    template_path = f'marketplace/themes/{tpl.folder_name}/index.html'
    context = {'template': tpl, 'is_preview': True}
    # optionally add products/menu if theme type needs it
    if tpl.category == 'ecommerce' and UserProduct:
        context['products'] = UserProduct.objects.filter(user=tpl.owner)
    return render(request, template_path, context)


# -----------------------
# Helper utilities
# -----------------------
def safe_extract_zip(zip_path, extract_to):
    os.makedirs(extract_to, exist_ok=True)
    with zipfile.ZipFile(zip_path, 'r') as zf:
        for member in zf.infolist():
            member_name = member.filename
            # skip suspicious entries
            if member_name.startswith('/') or '..' in member_name.replace('\\', '/'):
                continue
            if member_name.startswith('__MACOSX') or '/__MACOSX' in member_name:
                continue
            target_path = os.path.normpath(os.path.join(extract_to, member_name))
            if not target_path.startswith(os.path.normpath(extract_to)):
                continue
            base_dir = os.path.dirname(target_path)
            if base_dir and not os.path.exists(base_dir):
                os.makedirs(base_dir, exist_ok=True)
            try:
                zf.extract(member, extract_to)
            except Exception:
                # skip problematic file
                continue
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
    import re
    def repl(m):
        attr = m.group(1)
        path = m.group(2).strip()
        if path.startswith('http') or path.startswith('//') or path.startswith('/') or path.startswith('data:'):
            return m.group(0)
        newp = published_base_url + path
        return f'{attr}="{newp}"'
    return re.sub(r'(src|href)=["\']([^"\']+)["\']', repl, html_text, flags=re.IGNORECASE)


def zip_dir_to_bytesio(folder_path, replace_dict=None):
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
                        zf.write(full, arc)
                else:
                    zf.write(full, arc)
    buf.seek(0)
    return buf


# -----------------------
# Cart views (simple)
# -----------------------
# Note: ensure you have CartItem model in models.py (see comment near top)
@login_required
def add_to_cart(request, slug):
    tpl = get_object_or_404(Template, slug=slug)
    # create if not exists
    from .models import CartItem
    CartItem.objects.get_or_create(user=request.user, template=tpl)
    # redirect back to template list or show small toast
    return redirect('marketplace:cart')


@login_required
def cart(request):
    from .models import CartItem
    items = CartItem.objects.filter(user=request.user).select_related('template')
    total = sum(item.template.price for item in items)
    return render(request, 'marketplace/cart.html', {'items': items, 'total': total})


@login_required
def remove_cart_item(request, item_id):
    from .models import CartItem
    CartItem.objects.filter(id=item_id, user=request.user).delete()
    return redirect('marketplace:cart')


# -----------------------
# Razorpay: create order + verify
# -----------------------
@login_required
def create_order(request, template_id):
    """
    Create a Razorpay order for a single template (or called from cart checkout).
    Expects template_id (int). Returns JSON with order details.
    """
    tpl = get_object_or_404(Template, id=template_id)
    amount = int(tpl.price * 100)  # paise
    if not razorpay_client:
        return JsonResponse({'error': 'Razorpay not configured'}, status=500)
    order = razorpay_client.order.create({
        'amount': amount,
        'currency': 'INR',
        'receipt': f'tpl_{tpl.id}_{timezone.now().timestamp()}',
        'payment_capture': 1
    })
    return JsonResponse({
        'order_id': order.get('id'),
        'key': settings.RAZORPAY_KEY_ID,
        'amount': amount,
        'template_id': tpl.id,
        'template_name': tpl.name,
    })


@csrf_exempt
@require_http_methods(['POST'])
def verify_payment(request):
    """
    Verify Razorpay signature & mark Purchase paid.
    Expects razorpay_order_id, razorpay_payment_id, razorpay_signature, template_id (or template_ids list)
    """
    data = request.POST or request.body.decode('utf-8')
    # If sent as x-www-form-urlencoded, request.POST works
    if isinstance(data, str):
        # maybe JSON
        try:
            payload = json.loads(data)
        except Exception:
            payload = {}
    else:
        payload = dict(data)

    required = ['razorpay_order_id', 'razorpay_payment_id', 'razorpay_signature', 'template_id']
    if not all(k in payload for k in required):
        return JsonResponse({'status': 'missing_fields'}, status=400)

    if not razorpay_client:
        return JsonResponse({'status': 'rzp_not_configured'}, status=500)

    try:
        razorpay_client.utility.verify_payment_signature({
            'razorpay_order_id': payload['razorpay_order_id'],
            'razorpay_payment_id': payload['razorpay_payment_id'],
            'razorpay_signature': payload['razorpay_signature'],
        })
        # mark purchase
        tpl = Template.objects.get(id=payload['template_id'])
        purchase, _ = Purchase.objects.get_or_create(user=request.user, template=tpl)
        purchase.paid = True
        purchase.purchased_at = timezone.now()
        purchase.save()
        # optional: clear from cart if exists
        try:
            from .models import CartItem
            CartItem.objects.filter(user=request.user, template=tpl).delete()
        except Exception:
            pass
        return JsonResponse({'status': 'success'})
    except Exception as e:
        print('Razorpay verification error:', e)
        return JsonResponse({'status': 'failure', 'error': str(e)}, status=400)


@login_required
def checkout_cart(request):
    from .models import CartItem
    items = CartItem.objects.filter(user=request.user).select_related('template')
    if not items.exists():
        return JsonResponse({'error': 'cart_empty'}, status=400)
    total_amount = int(sum(i.template.price * i.quantity for i in items) * 100)
    order = razorpay_client.order.create({
        'amount': total_amount,
        'currency': 'INR',
        'receipt': f'cart_{request.user.id}_{timezone.now().timestamp()}',
        'payment_capture': 1
    })
    template_ids = [i.template.id for i in items]
    return JsonResponse({
        'order_id': order.get('id'),
        'key': settings.RAZORPAY_KEY_ID,
        'amount': total_amount,
        'template_ids': template_ids,
    })


# -----------------------
# Checkout from cart: create combined order logic (simple)
# -----------------------
# @login_required
# def checkout_cart(request):
#     """
#     Example: when proceeding from cart, create a single order for the total amount.
#     For Razorpay you might create a single order and attach metadata of item IDs.
#     This view returns JSON similar to create_order.
#     """
#     from .models import CartItem
#     items = CartItem.objects.filter(user=request.user).select_related('template')
#     if not items.exists():
#         return JsonResponse({'error': 'cart_empty'}, status=400)
#     total_amount = int(sum(i.template.price for i in items) * 100)
#     if not razorpay_client:
#         return JsonResponse({'error': 'Razorpay not configured'}, status=500)
#     order = razorpay_client.order.create({
#         'amount': total_amount,
#         'currency': 'INR',
#         'receipt': f'cart_{request.user.id}_{timezone.now().timestamp()}',
#         'payment_capture': 1
#     })
#     # return order id and also list of template ids so front-end can pass back on verify
#     template_ids = [i.template.id for i in items]
#     return JsonResponse({
#         'order_id': order.get('id'),
#         'key': settings.RAZORPAY_KEY_ID,
#         'amount': total_amount,
#         'template_ids': template_ids,
#     })


# -----------------------
# Download template (advanced) - Option B
# Supports:
#  - GET -> render preview (index.html) as-is
#  - POST -> accept JSON { products: [...], images base64 } and build ZIP with embedded assets
# -----------------------
@login_required
def download_template(request, template_id):
    tpl = get_object_or_404(Template, id=template_id)

    # Require purchase
    if not Purchase.objects.filter(user=request.user, template=tpl, paid=True).exists():
        return HttpResponseForbidden('Purchase required.')

    template_base = os.path.join(settings.BASE_DIR, 'templates', 'marketplace', 'themes', tpl.folder_name)
    static_src = os.path.join(settings.BASE_DIR, 'static', 'marketplace', tpl.folder_name)

    # GET -> render preview page (in browser)
    if request.method == 'GET':
        return render(request, f'marketplace/themes/{tpl.folder_name}/index.html', {'template': tpl, 'is_preview': False})

    # POST -> receive JSON payload with optional 'products' list where each product can include image_data (data URI)
    if request.method == 'POST':
        try:
            payload = json.loads(request.body.decode('utf-8'))
        except Exception:
            payload = {}

        products = payload.get('products', [])

        # Render index.html with products context (if template expects products_for_export)
        context = {'template': tpl, 'is_preview': False, 'products_for_export': products}
        rendered_html = render_to_string(f'marketplace/themes/{tpl.folder_name}/index.html', context)

        # Create ZIP in memory
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, 'w', zipfile.ZIP_DEFLATED) as zf:
            # Add rendered index.html (with rewritten asset paths maybe)
            zf.writestr('index.html', rendered_html)

            # Add static folder files
            if os.path.isdir(static_src):
                for root, dirs, files in os.walk(static_src):
                    for f in files:
                        full = os.path.join(root, f)
                        rel = os.path.relpath(full, static_src)
                        zf.write(full, os.path.join('assets', rel))

            # Add product images provided as data URIs
            for prod in products:
                img_data = prod.get('image_data')
                fname = prod.get('filename') or f"{slugify(prod.get('name', 'item'))}.png"
                if img_data and img_data.startswith('data:'):
                    try:
                        header, b64 = img_data.split(',', 1)
                        blob = base64.b64decode(b64)
                        # Ensure assets/images dir exists inside ZIP
                        zf.writestr(os.path.join('assets', 'images', fname), blob)
                    except Exception as e:
                        # skip invalid images
                        print('Failed to decode product image', e)

        zip_buf.seek(0)
        filename = f"{slugify(tpl.name)}_{request.user.username}.zip"
        response = HttpResponse(zip_buf.getvalue(), content_type='application/zip')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response

    return HttpResponse(status=405)


# -----------------------
# Dashboard / upload / edit / save / preview_file
# -----------------------
@login_required
def template_dashboard(request, template_id):
    tpl = get_object_or_404(Template, id=template_id)
    # require purchase
    if not Purchase.objects.filter(user=request.user, template=tpl, paid=True).exists():
        return HttpResponseForbidden('Purchase required.')

    user_tpl, _ = UserTemplate.objects.get_or_create(user=request.user, template=tpl)
    user_products = UserProduct.objects.filter(user_template=user_tpl) if UserProduct else []
    return render(request, 'marketplace/dashboard.html', {'template': tpl, 'user_tpl': user_tpl, 'user_products': user_products})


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
                    shutil.rmtree(extract_dir, ignore_errors=True)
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
        raise Http404('Template not extracted yet.')

    file_list = []
    for root, dirs, files in os.walk(base):
        for f in files:
            if f.lower().endswith(('.html', '.css', '.js', '.json', '.txt')):
                rel = os.path.relpath(os.path.join(root, f), base)
                file_list.append(rel)

    file_to_open = request.GET.get('file') or find_first_html(base) or (file_list[0] if file_list else None)
    file_content = ''
    if file_to_open:
        open_path = os.path.join(base, file_to_open)
        if os.path.exists(open_path):
            with open(open_path, 'r', encoding='utf-8', errors='ignore') as fh:
                file_content = fh.read()

    preview_index = ut.get_preview_index() if hasattr(ut, 'get_preview_index') else None
    preview_rel = os.path.relpath(preview_index, base) if preview_index else None

    return render(request, 'marketplace/editor.html', {
        'ut': ut,
        'file_list': sorted(file_list),
        'file_to_open': file_to_open,
        'file_content': file_content,
        'preview_rel': preview_rel,
    })


@login_required
@require_http_methods(['POST'])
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
    ut.updated_at = timezone.now()
    ut.save()
    return JsonResponse({'status': 'ok'})


@login_required
def preview_file(request, ut_id, relpath):
    ut = get_object_or_404(UserTemplate, id=ut_id, user=request.user)
    base = ut.get_extract_dir()
    relpath = unquote(relpath)
    full = os.path.normpath(os.path.join(base, relpath))
    if not full.startswith(os.path.normpath(base)):
        raise Http404('Invalid file path')
    if not os.path.exists(full):
        raise Http404('File not found')
    content_type, _ = mimetypes.guess_type(full)
    if content_type is None:
        content_type = 'application/octet-stream'
    return FileResponse(open(full, 'rb'), content_type=content_type)


# -----------------------
# Publish helpers
# -----------------------
@login_required
def publish_user_template(request, template_id):
    tpl = get_object_or_404(Template, id=template_id, owner=request.user)
    template_folder = os.path.join(settings.MEDIA_ROOT, 'user_templates', str(tpl.id))
    if not os.path.exists(template_folder):
        return HttpResponseRedirect(reverse('marketplace:template_detail', args=[tpl.slug]))

    zip_folder = os.path.join(settings.MEDIA_ROOT, 'published_templates')
    os.makedirs(zip_folder, exist_ok=True)
    zip_filename = f'{tpl.slug}_published.zip'
    zip_path = os.path.join(zip_folder, zip_filename)
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
        for root, dirs, files in os.walk(template_folder):
            for file in files:
                full_path = os.path.join(root, file)
                arcname = os.path.relpath(full_path, template_folder)
                zipf.write(full_path, arcname)

    tpl.published_zip_url = f'user_templates/published_templates/{zip_filename}'
    tpl.save()
    return HttpResponseRedirect(reverse('marketplace:template_detail', args=[tpl.slug]))


@login_required
def publish_template(request, template_id):
    tpl = get_object_or_404(Template, id=template_id)
    if request.user != tpl.owner:
        return redirect('marketplace:template_detail', slug=tpl.slug)
    tpl.is_published = True
    tpl.save()
    return redirect('marketplace:template_detail', slug=tpl.slug)


def preview_template_fullscreen(request, slug):
    tpl = get_object_or_404(Template, slug=slug)

    context = {
        "template": tpl,
        "preview_url": f"/themes/{tpl.folder_name}/index.html",
        "title": tpl.name,
        "price": tpl.price,
        "author": tpl.owner.username,
    }

    return render(request, "marketplace/fullscreen_preview.html", context)





def cart(request):
    cart_ids = request.session.get("cart", [])
    templates = Template.objects.filter(id__in=cart_ids)
    return render(request, "marketplace/cart.html", {"templates": templates})

def checkout(request):
    cart = request.session.get('cart', [])

    if not cart:
        return redirect("marketplace:cart_page")

    templates = Template.objects.filter(id__in=cart)
    total = sum(t.price for t in templates)

    client = razorpay.Client(auth=(
        settings.RAZORPAY_KEY_ID,
        settings.RAZORPAY_KEY_SECRET
    ))

    order = client.order.create({
        "amount": int(total * 100),
        "currency": "INR",
        "payment_capture": 1,
    })

    return render(request, "marketplace/checkout.html", {
        "order": order,
        "total": total,
        "key": settings.RAZORPAY_KEY_ID
    })


@csrf_exempt
def verify_payment_cart(request):
    if request.method == "POST":
        payment_id = request.POST.get("razorpay_payment_id")
        order_id = request.POST.get("razorpay_order_id")
        signature = request.POST.get("razorpay_signature")

        client = razorpay.Client(auth=(
            settings.RAZORPAY_KEY_ID,
            settings.RAZORPAY_KEY_SECRET
        ))

        try:
            client.utility.verify_payment_signature({
                "razorpay_payment_id": payment_id,
                "razorpay_order_id": order_id,
                "razorpay_signature": signature
            })

            # Store purchased templates
            purchased = request.session.get('cart', [])
            request.session["purchased"] = purchased

            # Clear cart after payment
            request.session['cart'] = []

            return JsonResponse({
                "status": "success",
                "redirect": "/downloads/"
            })

        except:
            return JsonResponse({"status": "failed"})




@login_required
def cart_view(request):
    cart = request.session.get('cart', {})
    cart_items = []
    total = 0

    for template_id, quantity in cart.items():
        template = Template.objects.get(id=template_id)
        amount = template.price * quantity
        total += amount
        cart_items.append({
            'template': template,
            'quantity': quantity,
            'amount': amount
        })

    return render(request, 'marketplace/cart.html', {
        'cart_items': cart_items,
        'total': total
    })


@login_required
def remove_from_cart(request, template_id):
    cart = request.session.get('cart', {})
    cart.pop(str(template_id), None)
    request.session['cart'] = cart
    return redirect('marketplace:cart_view')

@login_required
def add_to_cart(request, template_id):
    cart = request.session.get('cart', {})
    cart[str(template_id)] = cart.get(str(template_id), 1)
    request.session['cart'] = cart
    return redirect('marketplace:cart_view')


@login_required
def checkout_cart(request):
    cart = request.session.get('cart', {})
    if not cart:
        return JsonResponse({'error': 'cart_empty'}, status=400)
    total_amount = int(sum(Template.objects.get(id=k).price * v for k,v in cart.items()) * 100)
    order = razorpay_client.order.create({
        'amount': total_amount,
        'currency': 'INR',
        'receipt': f'cart_{request.user.id}_{timezone.now().timestamp()}',
        'payment_capture': 1
    })
    return JsonResponse({'order_id': order['id'], 'key': settings.RAZORPAY_KEY_ID, 'amount': total_amount, 'template_ids': list(cart.keys())})

@csrf_exempt
@login_required
def verify_payment_cart(request):
    if request.method == "POST":
        payment_id = request.POST.get("razorpay_payment_id")
        order_id = request.POST.get("razorpay_order_id")
        signature = request.POST.get("razorpay_signature")

        client = razorpay.Client(auth=(
            settings.RAZORPAY_KEY_ID,
            settings.RAZORPAY_KEY_SECRET
        ))

        try:
            # Verify payment signature
            client.utility.verify_payment_signature({
                "razorpay_payment_id": payment_id,
                "razorpay_order_id": order_id,
                "razorpay_signature": signature
            })

            # Get cart items
            cart = request.session.get('cart', {})
            
            if not cart:
                return JsonResponse({"status": "failed", "message": "Cart is empty"})

            # Create Purchase records for each template in cart
            purchased_templates = []
            for template_id, quantity in cart.items():
                template = Template.objects.get(id=template_id)
                
                # Create or update purchase record
                purchase, created = Purchase.objects.get_or_create(
                    user=request.user,
                    template=template,
                    defaults={'paid': True, 'purchased_at': timezone.now()}
                )
                
                # If purchase already exists, update it
                if not created:
                    purchase.paid = True
                    purchase.purchased_at = timezone.now()
                    purchase.save()
                
                purchased_templates.append(template_id)

            # Store purchased template IDs in session for reference
            request.session["purchased"] = purchased_templates
            
            # Clear the cart
            request.session['cart'] = {}
            request.session.modified = True

            # Redirect to a success page showing all purchased templates
            return JsonResponse({
                "status": "success",
                "redirect": reverse('marketplace:purchase_success')
            })

        except Template.DoesNotExist:
            return JsonResponse({"status": "failed", "message": "Template not found"})
        except Exception as e:
            print("Razorpay verification failed:", e)
            return JsonResponse({"status": "failed", "message": str(e)})


@login_required
def purchase_success(request):
    """
    Display all purchased templates with download links
    """
    purchased_ids = request.session.get('purchased', [])
    
    # Get all purchases for this user (not just from this session)
    purchases = Purchase.objects.filter(
        user=request.user,
        paid=True
    ).select_related('template').order_by('-purchased_at')
    
    # Highlight recent purchases from this session
    recent_purchase_ids = [int(pid) for pid in purchased_ids]
    
    return render(request, 'marketplace/purchase_success.html', {
        'purchases': purchases,
        'recent_purchase_ids': recent_purchase_ids
    })


@login_required
def my_purchases(request):
    """
    Show all purchases for the logged-in user
    """
    purchases = Purchase.objects.filter(
        user=request.user,
        paid=True
    ).select_related('template').order_by('-purchased_at')
    
    return render(request, 'marketplace/my_purchases.html', {
        'purchases': purchases
    })


from django.shortcuts import render
from .models import Template   # your template model

def themes_page(request):
    templates = Template.objects.all()[:4]   # show first 4 templates
    return render(request, "marketplace/themes.html", {"templates": templates})


def cart_view(request):
    """
    Display cart contents - accessible to ALL users (no login required)
    Guest users can view cart, but must login to checkout
    """
    cart = request.session.get('cart', {})
    cart_items = []
    total = 0

    for template_id, quantity in cart.items():
        try:
            template = Template.objects.get(id=int(template_id))
            amount = template.price * quantity
            total += amount
            cart_items.append({
                'id': template.id,
                'template': template,
                'quantity': quantity,
                'amount': amount
            })
        except Template.DoesNotExist:
            continue

    context = {
        'cart_items': cart_items,
        'total': total,
        'is_authenticated': request.user.is_authenticated
    }
    
    return render(request, 'marketplace/cart.html', context)

