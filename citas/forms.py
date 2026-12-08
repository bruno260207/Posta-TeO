from django import forms

from .models import Paciente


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

    class Meta:
        model = Paciente
        fields = [
            "nombres",
            "apellidos",
            "tipo_documento",
            "numero_documento",
            "fecha_nacimiento",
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

    def __init__(self, *args, **kwargs):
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
        tipo_doc = datos.get("tipo_documento")
        numero = datos.get("numero_documento")
        if (
            tipo_doc
            and numero
            and Paciente.objects.filter(
                tipo_documento=tipo_doc, numero_documento=numero
            ).exists()
        ):
            raise forms.ValidationError(
                "Ya existe un paciente con ese documento. Si no lo ves en tu lista, "
                "comunícate con la posta."
            )
        return super().clean()