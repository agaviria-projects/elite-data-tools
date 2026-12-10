import tempfile
from pathlib import Path

import win32com.client

MAPI = "http://schemas.microsoft.com/mapi/proptag/"


def propiedad(objeto, etiqueta):
    try:
        return objeto.PropertyAccessor.GetProperty(MAPI + etiqueta)
    except Exception:
        return None


def main():
    outlook = win32com.client.GetActiveObject("Outlook.Application")
    explorador = outlook.ActiveExplorer()

    if explorador is None or explorador.Selection.Count != 1:
        print("Selecciona UN mensaje en la bandeja de Outlook.")
        return

    mensaje = explorador.Selection.Item(1)
    encontrados = 0

    print("=== DIAGNÓSTICO DEL COMPROBANTE INTERNO ===")

    with tempfile.TemporaryDirectory(prefix="diagnostico_lectura_") as carpeta:
        for numero in range(1, mensaje.Attachments.Count + 1):
            adjunto = mensaje.Attachments.Item(numero)

            if propiedad(adjunto, "0x37050003") != 5:
                continue

            encontrados += 1
            ruta = Path(carpeta) / f"comprobante_{numero}.msg"
            adjunto.SaveAsFile(str(ruta))

            interno = None
            try:
                interno = outlook.Session.OpenSharedItem(str(ruta))
                clase = str(interno.MessageClass or "").upper()

                tipos = {
                    "REPORT.IPM.NOTE.IPNRN": "Confirmación de lectura",
                    "REPORT.IPM.NOTE.IPNNRN": "Aviso de no lectura",
                    "REPORT.IPM.NOTE.NDR": "Entrega fallida",
                    "IPM.NOTE": "Correo normal",
                }

                print("Tipo interno:", tipos.get(clase, "Otro tipo"))

                tiene_id = any(
                    propiedad(interno, etiqueta)
                    for etiqueta in (
                        "0x1046001F", "0x1046001E",
                        "0x1042001F", "0x1042001E",
                    )
                )
                tiene_etiqueta = bool(propiedad(interno, "0x00310102"))
                tiene_remitente = any(
                    propiedad(interno, etiqueta)
                    for etiqueta in (
                        "0x5D01001F", "0x5D01001E",
                        "0x0C1F001F", "0x0C1F001E",
                    )
                )

                print("Identificador de vinculación:", "SÍ" if tiene_id else "NO")
                print("Etiqueta de reporte:", "SÍ" if tiene_etiqueta else "NO")
                print("Propiedad de remitente:", "SÍ" if tiene_remitente else "NO")

            finally:
                if interno is not None:
                    interno.Close(1)  # Cerrar sin guardar.
                    interno = None

    if not encontrados:
        print("No se encontraron elementos incrustados.")

    print("No se enviaron correos ni se modificó el seguimiento.")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("No se completó la revisión del adjunto.")
        print("No compartas el mensaje ni errores con información empresarial.")