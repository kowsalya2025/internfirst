# marketplace/forms.py
from django import forms
from .models import UserTemplate

class UploadTemplateForm(forms.ModelForm):
    class Meta:
        model = UserTemplate
        fields = ['uploaded_zip']

class EditFileForm(forms.Form):
    path = forms.CharField(widget=forms.HiddenInput)
    content = forms.CharField(widget=forms.Textarea, required=False)
