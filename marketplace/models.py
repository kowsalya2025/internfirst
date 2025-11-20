# marketplace/models.py
import os
import shutil
import zipfile
from django.db import models
from django.conf import settings
from django.utils import timezone
from django.urls import reverse
from django.contrib.auth.models import User


def user_template_upload_to(instance, filename):
    # uploaded original zip storage
    return f'user_uploaded_templates/{instance.user.id}/{instance.template.id}/{filename}'

class Template(models.Model):
    CATEGORY_CHOICES = [
        ("modern_business", "Modern Business"),
        ("ecommerce", "E-Commerce"),
        ("restaurant", "Restaurant"),
        ("portfolio", "Portfolio"),
    ]

    name = models.CharField(max_length=200)
    slug = models.SlugField(unique=True)
    category = models.CharField(max_length=100, null=True, blank=True, choices=CATEGORY_CHOICES)
    file = models.FileField(upload_to='template_files/', null=True, blank=True)




    price = models.DecimalField(max_digits=6, decimal_places=2)

    preview_image = models.ImageField(upload_to="template_previews/", null=True, blank=True)
    folder_name = models.CharField(max_length=200, help_text="Folder name inside themes/ directory.", blank=True)
    zip_file = models.FileField(upload_to="templates/files/", blank=True, null=True)

    created_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return self.name

    def get_published_dir(self):
        """
        Return filesystem path where published instance will be stored.
        Uses MEDIA_ROOT/public_templates/<template_id>/
        """
        return os.path.join(settings.MEDIA_ROOT, 'public_templates', str(self.id))

    def get_published_url(self):
        """
        Base URL for published files (served from MEDIA_URL)
        """
        return f"{settings.MEDIA_URL}public_templates/{self.id}/"


class Purchase(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    template = models.ForeignKey(Template, on_delete=models.CASCADE)
    paid = models.BooleanField(default=False)
    purchased_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"{self.user} - {self.template} - paid:{self.paid}"


class UserTemplate(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    template = models.ForeignKey(Template, on_delete=models.CASCADE)
    header_text = models.CharField(max_length=255, blank=True)
    footer_text = models.CharField(max_length=255, blank=True)

    # Where this user's uploaded template files are extracted to:
    extracted_path = models.CharField(max_length=1000, blank=True)

    # Original uploaded zip (optional)
    uploaded_zip = models.FileField(upload_to=user_template_upload_to, blank=True, null=True)

    # Ready-to-publish marker
    published = models.BooleanField(default=False)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('user', 'template')

    def __str__(self):
        return f"{self.user.username} - {self.template.name}"

    def get_extract_dir(self):
        """
        Directory on disk where user's uploaded template is extracted.
        Example: MEDIA_ROOT/user_templates/<user_id>/<user_template_id>/
        """
        return os.path.join(settings.MEDIA_ROOT, 'user_templates', str(self.user.id), str(self.id))

    def get_preview_index(self):
        """
        Try index.html by default; you can make this smarter later (scan for index.*)
        """
        base = self.get_extract_dir()
        candidates = ['index.html', 'index.htm', 'home.html']
        for c in candidates:
            p = os.path.join(base, c)
            if os.path.exists(p):
                return p
        # fallback: first html file found
        for root, dirs, files in os.walk(base):
            for f in files:
                if f.lower().endswith('.html'):
                    return os.path.join(root, f)
        return None




