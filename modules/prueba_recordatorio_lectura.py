"""Prueba aislada de Outlook clasico. Nunca usa destinatarios de produccion.

Ejecutar con Python en Windows. Requiere pywin32 y una sesion interactiva.
No se debe cerrar esta ventana durante los cinco minutos de seguimiento.
"""
from __future__ import annotations

import html
import json
import queue
import shutil
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk


CORREO_PRUEBA = "h.gaviria@eliteingenieros.com.co"
ESPERA_SEGUNDOS = 300
INTERVALO_SEGUNDOS = 15
CLASE_LECTURA = "REPORT.IPM.NOTE.IPNRN"
CLASE_NO_LECTURA = "REPORT.IPM.NOTE.IPNNRN"
PR_SMTP = "http://schemas.microsoft.com/mapi/proptag/0x39FE001E"
VERSION_PRUEBA = "3"


def decidir(lectura: bool, vencido: bool, intento_previo: bool) -> str:
    if lectura:
        return "confirmado"
    if intento_previo:
        return "terminado"
    return "recordar" if vencido else "esperar"


def obtener_cuenta(outlook):
    for cuenta in outlook.Session.Accounts:
        if str(cuenta.SmtpAddress or "").strip().lower() == CORREO_PRUEBA:
            return cuenta
    raise RuntimeError(
        f"No se encontro la cuenta {CORREO_PRUEBA} en Outlook clasico. "
        "No se utilizara ninguna otra cuenta. Abra Outlook con esa cuenta."
    )


def comprobar_destino(correo):
    if str(correo.CC or "").strip() or str(correo.BCC or "").strip():
        raise RuntimeError("Bloqueo de seguridad: la prueba no permite CC ni CCO.")
    if not correo.Recipients.ResolveAll() or correo.Recipients.Count != 1:
        raise RuntimeError("Bloqueo: debe existir un unico destinatario resuelto.")
    entrada = correo.Recipients.Item(1).AddressEntry
    if str(entrada.Type).upper() == "EX":
        usuario = entrada.GetExchangeUser()
        direccion = str(usuario.PrimarySmtpAddress or "") if usuario else ""
    else:
        direccion = str(entrada.Address or "")
    if not direccion:
        direccion = str(entrada.PropertyAccessor.GetProperty(PR_SMTP) or "")
    if direccion.strip().lower() != CORREO_PRUEBA:
        raise RuntimeError("Bloqueo: el destinatario no es el correo de prueba.")
    cuenta = correo.SendUsingAccount
    remitente = "" if cuenta is None else str(cuenta.SmtpAddress or "").strip().lower()
    if remitente != CORREO_PRUEBA:
        raise RuntimeError(
            "Bloqueo: la cuenta remitente no es la autorizada. "
            f"Esperada: {CORREO_PRUEBA}. Outlook devuelve: {remitente or 'sin asignar'}."
        )


def fijar_cuenta_remitente(correo, cuenta):
    """Asignar una referencia Account real en COM, no un valor de Python."""
    import pythoncom

    if str(cuenta.SmtpAddress or "").strip().lower() != CORREO_PRUEBA:
        raise RuntimeError("No se puede asignar una cuenta diferente de la de prueba.")
    identificador = correo._oleobj_.GetIDsOfNames("SendUsingAccount")
    correo._oleobj_.Invoke(
        identificador, 0, pythoncom.DISPATCH_PROPERTYPUTREF, 0, cuenta
    )


def construir_correo(outlook, cuenta, asunto, cuerpo, adjunto=None, lectura=True):
    correo = outlook.CreateItem(0)
    fijar_cuenta_remitente(correo, cuenta)
    correo.SaveSentMessageFolder = cuenta.DeliveryStore.GetDefaultFolder(5)
    correo.DeleteAfterSubmit = False
    correo.To = CORREO_PRUEBA
    correo.CC = ""
    correo.BCC = ""
    correo.Subject = asunto
    correo.ReadReceiptRequested = bool(lectura)
    correo.HTMLBody = cuerpo
    if adjunto is not None:
        correo.Attachments.Add(str(adjunto.resolve()))
    # Materializar el borrador antes de leer la cuenta asignada. Guardar
    # no envia: Send se ejecuta solo despues de verificar el destinatario.
    correo.Save()
    fijar_cuenta_remitente(correo, cuenta)
    comprobar_destino(correo)
    return correo


def mensajes_con_token(carpeta, token):
    # Token generado internamente: solo letras, numeros y guiones.
    filtro = '@SQL="urn:schemas:httpmail:subject" LIKE \'%' + token + '%\''
    return carpeta.Items.Restrict(filtro)


def buscar_enviado(carpeta, token, asunto):
    for mensaje in mensajes_con_token(carpeta, token):
        if str(mensaje.Subject or "") == asunto and bool(mensaje.Sent):
            return str(mensaje.SentOn)
    return None


def buscar_confirmacion(carpeta, token, profundidad=0):
    if profundidad > 20:
        raise RuntimeError("No se pudo revisar toda la estructura de la bandeja.")
    no_leido = False
    for mensaje in mensajes_con_token(carpeta, token):
        clase = str(mensaje.MessageClass or "").upper()
        # Un correo normal marcado como leido NO es una confirmacion.
        # Una confirmacion de entrega o de no lectura tampoco es lectura.
        if clase == CLASE_LECTURA:
            return True, no_leido
        if clase == CLASE_NO_LECTURA:
            no_leido = True
    for subcarpeta in carpeta.Folders:
        leido, negativo = buscar_confirmacion(subcarpeta, token, profundidad + 1)
        no_leido = no_leido or negativo
        if leido:
            return True, no_leido
    return False, no_leido


def escribir_estado(ruta, estado):
    temporal = ruta.with_suffix(".tmp")
    temporal.write_text(json.dumps(estado, ensure_ascii=False, indent=2), encoding="utf-8")
    temporal.replace(ruta)


def ejecutar_prueba(publicar, detener, carpeta_base, adjunto):
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    estado = {}
    ruta_estado = None
    try:
        # Usar los setters tipados de Outlook. El despacho dinamico puede
        # conservar SendUsingAccount como atributo Python sin fijarlo en COM.
        outlook = win32com.client.gencache.EnsureDispatch(
            "Outlook.Application", bForDemand=0
        )
        cuenta = obtener_cuenta(outlook)
        bandeja = cuenta.DeliveryStore.GetDefaultFolder(6)
        enviados = cuenta.DeliveryStore.GetDefaultFolder(5)
        token = "DS-PRUEBA-" + uuid.uuid4().hex
        asunto = f"[PRUEBA {token}] Validación posibles hallazgos descargues de información"
        carpeta = carpeta_base / token
        carpeta.mkdir(parents=True, exist_ok=False)
        ruta_estado = carpeta / "estado.json"
        copia_adjunto = None
        if adjunto:
            copia_adjunto = carpeta / adjunto.name
            shutil.copy2(adjunto, copia_adjunto)
        estado = {
            "id": token, "destinatario": CORREO_PRUEBA, "asunto": asunto,
            "inicio_local": datetime.now().isoformat(timespec="seconds"),
            "estado": "preparado", "intento_original": False,
            "intento_recordatorio": False, "confirmacion_recibida": False,
        }
        cuerpo = (
            '<html><body style="font-family:Segoe UI,Arial,sans-serif">'
            '<h2>Prueba de seguimiento de lectura</h2>'
            '<p>Este correo se envia solamente a tu misma cuenta. No se han '
            'incluido destinatarios reales ni copias.</p>'
            '<p>Si no se detecta una confirmacion de lectura del mensaje en '
            '5 minutos despues de comprobar su envio, se enviara un unico '
            'recordatorio a esta misma cuenta.</p>'
            '<p>La ausencia de confirmacion no demuestra que no se haya leido.</p>'
            f'<p>Identificador: {html.escape(token)}</p></body></html>'
        )
        correo = construir_correo(outlook, cuenta, asunto, cuerpo, copia_adjunto)
        if detener.is_set():
            estado["estado"] = "cancelado_antes_del_envio"
            escribir_estado(ruta_estado, estado)
            return
        # Registrar ANTES de Send: si Outlook falla, nunca reintentar a ciegas.
        estado.update(estado="envio_solicitado", intento_original=True)
        escribir_estado(ruta_estado, estado)
        correo.Send()
        publicar("Envio solicitado solo a " + CORREO_PRUEBA + ".")
        publicar("Esperando comprobar el original en Elementos enviados...")
        limite_envio = time.monotonic() + 300
        while not detener.is_set():
            enviado = buscar_enviado(enviados, token, asunto)
            if enviado:
                break
            if time.monotonic() >= limite_envio:
                raise RuntimeError(
                    "No se comprobo el envio en 5 minutos. No se enviara recordatorio. "
                    "Revise Bandeja de salida y Elementos enviados."
                )
            detener.wait(INTERVALO_SEGUNDOS)
        else:
            estado["estado"] = "detenido"
            escribir_estado(ruta_estado, estado)
            return
        estado.update(estado="esperando_confirmacion", enviado_outlook=enviado)
        escribir_estado(ruta_estado, estado)
        publicar("Original encontrado en Enviados. Comienzan los 5 minutos.")
        publicar("Mantenga abiertas esta ventana y Outlook; no mueva ni borre los comprobantes.")
        limite_lectura = time.monotonic() + ESPERA_SEGUNDOS
        negativo_informado = False
        while not detener.is_set():
            # Ante error al leer Outlook se interrumpe: no equivale a no lectura.
            lectura, no_lectura = buscar_confirmacion(bandeja, token)
            accion = decidir(lectura, time.monotonic() >= limite_lectura,
                             estado["intento_recordatorio"])
            if accion == "confirmado":
                estado.update(estado="lectura_confirmada", confirmacion_recibida=True,
                              confirmacion_detectada_local=datetime.now().isoformat(timespec="seconds"))
                escribir_estado(ruta_estado, estado)
                publicar("CONFIRMACION RECIBIDA. No se enviara recordatorio. Prueba terminada.")
                return
            if no_lectura and not negativo_informado:
                publicar("Se recibio un informe de NO lectura; no cuenta como lectura confirmada.")
                negativo_informado = True
            if accion == "recordar":
                recordatorio = construir_correo(
                    outlook, cuenta, "[RECORDATORIO DE PRUEBA] " + asunto,
                    '<html><body style="font-family:Segoe UI,Arial,sans-serif">'
                    '<h2>Recordatorio de revision</h2>'
                    '<p>No se ha recibido confirmacion de lectura del correo de '
                    'prueba. Se comparte nuevamente para facilitar su consulta. '
                    'Esto no significa necesariamente que no lo haya abierto.</p>'
                    '<p>Este es el unico recordatorio de esta prueba.</p>'
                    f'<p>{html.escape(token)}</p></body></html>',
                    copia_adjunto, lectura=False,
                )
                if detener.is_set():
                    break
                estado.update(estado="recordatorio_solicitado", intento_recordatorio=True)
                escribir_estado(ruta_estado, estado)
                recordatorio.Send()
                publicar("Recordatorio solicitado SOLO a " + CORREO_PRUEBA + ".")
                publicar("Prueba terminada. No se enviaran mas recordatorios.")
                return
            restante = max(0, int(limite_lectura - time.monotonic()))
            publicar(f"Sin confirmacion por ahora. Faltan {restante // 60}:{restante % 60:02d}.")
            detener.wait(INTERVALO_SEGUNDOS)
        estado["estado"] = "detenido"
        escribir_estado(ruta_estado, estado)
        publicar("Seguimiento detenido. Los correos ya enviados no se retiran.")
    except Exception as error:
        if ruta_estado is not None and estado:
            estado["estado"] = "error_sin_reintento"
            estado["error"] = str(error)
            try:
                escribir_estado(ruta_estado, estado)
            except OSError:
                pass
        publicar("ERROR: " + str(error))
        publicar("No se reintentara el envio. Revise Outlook antes de iniciar otra prueba.")
    finally:
        pythoncom.CoUninitialize()


def main():
    app = tk.Tk()
    app.title("DataSuite - Prueba aislada de recordatorio v" + VERSION_PRUEBA)
    app.geometry("850x560")
    app.minsize(730, 480)
    marco = ttk.Frame(app, padding=16)
    marco.pack(fill="both", expand=True)
    ttk.Label(marco, text="Prueba de recordatorio solo a tu correo",
              font=("Segoe UI", 15, "bold")).pack(anchor="w")
    ttk.Label(marco, text=f"De y para: {CORREO_PRUEBA} | Sin CC ni CCO | Espera: 5 minutos").pack(anchor="w", pady=(8, 4))
    ttk.Label(marco, text="No modifica DataSuite ni envia a ingenieros. Requiere Outlook clasico.").pack(anchor="w")
    ttk.Label(marco, text="Abrir el correo no garantiza confirmacion: depende de Outlook.").pack(anchor="w", pady=(4, 10))
    archivo = tk.StringVar(value="Sin adjunto (opcional)")
    ruta_adjunto = [None]
    fila_archivo = ttk.Frame(marco)
    fila_archivo.pack(fill="x", pady=6)
    ttk.Label(fila_archivo, textvariable=archivo).pack(side="left", fill="x", expand=True)

    def seleccionar():
        ruta = filedialog.askopenfilename(title="Adjunto de prueba opcional",
                                          filetypes=[("Excel", "*.xlsx"), ("Todos", "*.*")])
        if ruta:
            ruta_adjunto[0] = Path(ruta)
            archivo.set(Path(ruta).name)

    elegir = ttk.Button(fila_archivo, text="Elegir adjunto", command=seleccionar)
    elegir.pack(side="right")
    acciones = ttk.Frame(marco)
    acciones.pack(fill="x", pady=8)
    cola = queue.Queue()
    detener = threading.Event()
    trabajador = [None]
    carpeta_base = Path(__file__).resolve().parent / "resultados_prueba_recordatorio"
    consola = tk.Text(marco, wrap="word", height=17, state="disabled")
    consola.pack(fill="both", expand=True)

    def publicar(texto):
        cola.put(datetime.now().strftime("%H:%M:%S") + "  " + texto)

    def iniciar():
        if trabajador[0] is not None and trabajador[0].is_alive():
            return
        if not messagebox.askyesno(
            "Confirmar prueba real solo a tu cuenta",
            f"Se enviara UN correo a {CORREO_PRUEBA}.\n\n"
            "Si no se recibe confirmacion en 5 minutos, se enviara UN recordatorio "
            "a la misma cuenta. Sin destinatarios reales ni copias.\n\n¿Iniciar?",
        ):
            return
        try:
            import pythoncom  # noqa: F401
            import win32com.client  # noqa: F401
        except ImportError:
            messagebox.showerror("Falta dependencia", "Ejecute: python -m pip install pywin32")
            return
        detener.clear()
        iniciar_boton.configure(state="disabled")
        elegir.configure(state="disabled")
        trabajador[0] = threading.Thread(target=ejecutar_prueba,
            args=(publicar, detener, carpeta_base, ruta_adjunto[0]), daemon=True)
        trabajador[0].start()

    iniciar_boton = ttk.Button(acciones, text="Enviar prueba e iniciar seguimiento", command=iniciar)
    iniciar_boton.pack(side="left")
    ttk.Button(acciones, text="Detener seguimiento", command=detener.set).pack(side="left", padx=8)

    def actualizar():
        while True:
            try:
                texto = cola.get_nowait()
            except queue.Empty:
                break
            consola.configure(state="normal")
            consola.insert("end", texto + "\n")
            consola.see("end")
            consola.configure(state="disabled")
        if trabajador[0] is not None and not trabajador[0].is_alive():
            elegir.configure(state="normal")
            iniciar_boton.configure(state="normal")
        app.after(300, actualizar)

    def cerrar():
        if trabajador[0] is not None and trabajador[0].is_alive():
            if not messagebox.askyesno("Detener prueba", "Cerrar detendra el seguimiento. ¿Continuar?"):
                return
        detener.set()
        app.destroy()

    app.protocol("WM_DELETE_WINDOW", cerrar)
    publicar("Version " + VERSION_PRUEBA + ". No se enviara nada hasta pulsar el boton y confirmar.")
    app.after(300, actualizar)
    app.mainloop()


if __name__ == "__main__":
    main()
