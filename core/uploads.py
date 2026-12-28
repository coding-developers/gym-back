"""Envio de imagens (logo, foto de aluno, produto). Devolve a URL para gravar no cadastro."""
import io
import uuid

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from PIL import Image, ImageOps
from rest_framework import serializers, status
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from core.access import allowed_gym_ids

MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 40_000_000


class UploadView(APIView):
    parser_classes = [MultiPartParser]

    def post(self, request):
        # Admin recém-criado e plataforma não têm academia, mas enviam logos.
        if request.user.level not in ("admin", "platform") and not allowed_gym_ids(request.user):
            self.permission_denied(request, "Sem permissão para enviar imagens.")
        file = request.FILES.get("file")
        if not file:
            raise serializers.ValidationError({"file": ["Envie uma imagem no campo file."]})
        if file.size > MAX_BYTES:
            raise serializers.ValidationError({"file": ["A imagem deve ter até 5 MB."]})
        try:
            image = Image.open(file, formats=("PNG", "JPEG", "WEBP"))
            if image.width * image.height > MAX_PIXELS:
                raise ValueError
            image = ImageOps.exif_transpose(image)
            image.thumbnail((1600, 1600))
            image = image.convert("RGBA" if "A" in image.getbands() or image.mode == "P" else "RGB")
            # Regravar descarta metadados e qualquer conteúdo escondido no arquivo.
            output = io.BytesIO()
            image.save(output, "WEBP", quality=85)
        except Exception:
            raise serializers.ValidationError({"file": ["Imagem inválida. Use PNG, JPG ou WEBP."]})
        name = default_storage.save(f"imagens/{uuid.uuid4().hex}.webp", ContentFile(output.getvalue()))
        return Response(
            {"url": request.build_absolute_uri(default_storage.url(name))},
            status=status.HTTP_201_CREATED,
        )
