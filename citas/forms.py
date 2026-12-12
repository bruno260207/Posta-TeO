from allauth.account.forms import LoginForm, SignupForm
from django import forms
from django.core.validators import RegexValidator

from .models import Paciente

validar_telefono = RegexValidator(
    r"^\+?[\d\s-]{7,20}$", "Escribe un teléfono válido, por ejemplo 987 654 321."
)


class PacienteForm(forms.ModelForm):
    # El tutor solo puede elegir nuevo o reingresante; "habitual" lo asigna la posta
    tipo = forms.ChoiceField(
        label="¿Se ha atendido antes en la posta?",
        choices=[
            (Paciente.Tipo.NUEVO, "No, es su primera vez (nuevo)"),
            (Paciente.Tipo.REINGRESANTE, "Sí, ya se atendió antes (reingresante)"),
        ],
        widget=forms.RadioSelect,
    )
    consentimiento_datos = forms.BooleanField(
        required=True,
        label=(
            "Autorizo el tratamiento de los datos personales del paciente para "
            "la gestión de citas de la posta."
        ),
    )
    telefono = forms.CharField(
        label="Teléfono de contacto",
        max_length=20,
        validators=[validar_telefono],
        widget=forms.TextInput(attrs={"type": "tel", "inputmode": "tel"}),
        help_text="Para avisarte si hay algún cambio en la cita.",
    )
    contacto_nombre = forms.CharField(
        label="Nombre de la persona de contacto",
        max_length=150,
        required=False,
        help_text="Opcional. Por ejemplo, el nombre del padre, madre o apoderado.",
    )

    class Meta:
        model = Paciente
        fields = [
            "nombres",
            "apellidos",
            "tipo_documento",
            "numero_documento",
            "fecha_nacimiento",
            "contacto_nombre",
            "telefono",
            "tipo",
            "consentimiento_datos",
        ]
        labels = {
            "tipo_documento": "Tipo de documento",
            "numero_documento": "Número de documento",
            "fecha_nacimiento": "Fecha de nacimiento",
        }
        widgets = {
            "fecha_nacimiento": forms.DateInput(
                attrs={"type": "date"}, format="%Y-%m-%d"
            ),
        }

    def __init__(self, *args, tutor=None, **kwargs):
        self.tutor = tutor
        self.existente = None
        super().__init__(*args, **kwargs)
        for campo in self.fields.values():
            clase = campo.widget.attrs.get("class", "")
            if isinstance(campo.widget, forms.CheckboxInput):
                campo.widget.attrs["class"] = f"{clase} form-check-input".strip()
            elif isinstance(campo.widget, forms.RadioSelect):
                pass
            elif isinstance(campo.widget, forms.Select):
                campo.widget.attrs["class"] = f"{clase} form-select".strip()
            else:
                campo.widget.attrs["class"] = f"{clase} form-control".strip()

    def clean(self):
        datos = self.cleaned_data
        self.existente = None
        tipo_doc = datos.get("tipo_documento")
        numero = datos.get("numero_documento")
        if tipo_doc and numero:
            existente = Paciente.objects.filter(
                tipo_documento=tipo_doc, numero_documento=numero
            ).first()
            if existente:
                if self.tutor and existente.tutor_id == self.tutor.id:
                    raise forms.ValidationError(
                        "Este paciente ya está en tu lista. Elígelo en la parte de arriba."
                    )
                # Lo registró la posta y aún no tiene cuenta: se vincula si la fecha coincide
                if (
                    existente.tutor_id is None
                    and existente.fecha_nacimiento == datos.get("fecha_nacimiento")
                ):
                    self.existente = existente
                    return datos
                raise forms.ValidationError(
                    "Ya existe un paciente con ese documento. Si es tu hijo/a y no lo ves "
                    "en tu lista, comunícate con la posta."
                )
        return super().clean()


class ContactoPacienteForm(forms.ModelForm):
    telefono = forms.CharField(
        label="Teléfono de contacto",
        max_length=20,
        validators=[validar_telefono],
        widget=forms.TextInput(attrs={"type": "tel", "inputmode": "tel"}),
    )
    contacto_nombre = forms.CharField(
        label="Nombre de la persona de contacto", max_length=150, required=False
    )

    class Meta:
        model = Paciente
        fields = ["contacto_nombre", "telefono"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for campo in self.fields.values():
            campo.widget.attrs["class"] = "form-control"


class MiLoginForm(LoginForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["login"].label = "Correo electrónico"
        self.fields["password"].label = "Contraseña"
        if "remember" in self.fields:
            self.fields["remember"].label = "Mantener mi sesión iniciada"


class MiSignupForm(SignupForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].label = "Correo electrónico"
        self.fields["password1"].label = "Contraseña"
        self.fields["password2"].label = "Repite tu contraseña"