import struct
import zlib

from django import forms
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from inventory.workflow import audit
from .models import User


MAX_BYTES = 512 * 1024
PNG = b"\x89PNG\r\n\x1a\n"


def validated_png(source):
    if not source.startswith(PNG):
        raise ValueError
    offset = len(PNG)
    compressed = bytearray()
    output = bytearray(PNG)
    width = height = stride = 0
    palette = ended = False
    while offset + 12 <= len(source):
        size, kind = struct.unpack_from(">I4s", source, offset)
        end = offset + 12 + size
        if end > len(source):
            raise ValueError
        data = source[offset + 8:end - 4]
        if zlib.crc32(kind + data) != struct.unpack_from(">I", source, end - 4)[0]:
            raise ValueError
        if kind == b"IHDR":
            if offset != len(PNG) or size != 13:
                raise ValueError
            width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", data)
            channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color)
            depths = (1, 2, 4, 8, 16) if color == 0 else (1, 2, 4, 8) if color == 3 else (8, 16)
            if not (0 < width <= 1600 and 0 < height <= 800 and channels and depth in depths) or any((compression, filtering, interlace)):
                raise ValueError
            stride = 1 + (width * channels * depth + 7) // 8
        elif not stride:
            raise ValueError
        elif kind == b"PLTE":
            if compressed or palette or not size or size % 3 or size > 768:
                raise ValueError
            palette = True
        elif kind == b"IDAT":
            if color == 3 and not palette:
                raise ValueError
            compressed.extend(data)
        elif kind == b"IEND":
            if size or end != len(source):
                raise ValueError
            ended = True
        elif kind == b"tRNS":
            if compressed or color not in (0, 2, 3) or (color == 3 and not palette):
                raise ValueError
        elif kind[0] & 32 == 0:
            raise ValueError
        if kind in (b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS"):
            output.extend(source[offset:end])
        offset = end
    if not ended or not compressed:
        raise ValueError
    stream = zlib.decompressobj()
    limit = stride * height
    pixels = stream.decompress(compressed, limit + 1)
    if len(pixels) != limit or not stream.eof or stream.unused_data or any(value > 4 for value in pixels[::stride]):
        raise ValueError
    return bytes(output)


class SignatureForm(forms.Form):
    image = forms.FileField(label="تصویر امضای ثبت‌شده", widget=forms.ClearableFileInput(attrs={"accept": "image/png"}))

    def clean_image(self):
        upload = self.cleaned_data["image"]
        if upload.size <= MAX_BYTES:
            try:
                return validated_png(upload.read(MAX_BYTES + 1))
            except (ValueError, zlib.error, struct.error):
                pass
        raise forms.ValidationError("تصویر PNG غیر درهم‌بافته، حداکثر ۵۱۲ کیلوبایت و ۱۶۰۰×۸۰۰ پیکسل انتخاب کنید.")


@login_required
@require_http_methods(["GET", "POST"])
def profile(request):
    form = SignatureForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            actor = User.objects.select_for_update().get(pk=request.user.pk, is_active=True)
            kind = "signature_replaced" if actor.signature_png else "signature_registered"
            actor.signature_png = form.cleaned_data["image"]
            actor.save(update_fields=["signature_png"])
            audit(actor, kind, f"USER-{actor.pk}")
        return redirect("accounts:signature")
    return render(request, "accounts/signature.html", {"form": form, "registered": bool(request.user.signature_png)})
