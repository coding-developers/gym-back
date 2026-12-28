"""Exclusão definitiva de um cliente, com tudo o que é dele."""
import re

from django.apps import apps
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Q

from company.models import Company

IMAGE = re.compile(r"imagens/[0-9a-f]{32}\.webp$")
IMAGE_FIELDS = ("logo", "avatar_url", "image_url")


def _models_with(*fields):
    for model in apps.get_models():
        found = [f.name for f in model._meta.concrete_fields if f.name in fields]
        if found:
            yield model, found


@transaction.atomic
def delete_tenant(tenant):
    gyms = list(Company.objects.filter(tenant_id=tenant.pk).values_list("pk", flat=True))
    images = _images_in([tenant.logo])
    # Todo registro aponta para o cliente ou para uma academia dele; o resto cai junto pelas FKs
    for model, fields in _models_with("tenant_id", "gym_id"):
        mine = Q()
        if "tenant_id" in fields:
            mine |= Q(tenant_id=tenant.pk)
        if "gym_id" in fields:
            mine |= Q(gym_id__in=gyms)
        rows = model.objects.filter(mine)
        for field in IMAGE_FIELDS:
            if any(f.name == field for f in model._meta.concrete_fields):
                images |= _images_in(rows.values_list(field, flat=True))
        rows.delete()
    tenant.delete()
    transaction.on_commit(lambda: _delete_images(images))


def _images_in(urls):
    return {found.group() for url in urls if (found := IMAGE.search(url or ""))}


def _delete_images(names):
    for name in names:
        # O endereço da imagem é texto livre: não apaga a que outro cliente também usa
        used = any(
            model.objects.filter(**{f"{field}__endswith": name}).exists()
            for model, fields in _models_with(*IMAGE_FIELDS) for field in fields
        )
        if not used:
            default_storage.delete(name)
