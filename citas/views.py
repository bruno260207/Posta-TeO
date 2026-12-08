from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.utils import timezone

from .forms import PacienteForm


def inicio(request):
    return render(request, "citas/inicio.html")


@login_required
def mis_pacientes(request):
    pacientes = request.user.pacientes.order_by("apellidos", "nombres")
    return render(request, "citas/mis_pacientes.html", {"pacientes": pacientes})


@login_required
def paciente_nuevo(request):
    form = PacienteForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        paciente = form.save(commit=False)
        paciente.tutor = request.user
        paciente.fecha_consentimiento = timezone.now()
        paciente.save()
        messages.success(request, f"Se registró a {paciente.nombres} correctamente.")
        return redirect("mis_pacientes")
    return render(request, "citas/paciente_form.html", {"form": form})