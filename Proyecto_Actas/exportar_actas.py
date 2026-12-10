from pathlib import Path
from datetime import datetime, date
from copy import copy
from collections import Counter
import os
import tempfile
from openpyxl import load_workbook, Workbook
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.utils.datetime import from_excel

BASE = Path(__file__).resolve().parent
FUENTE = BASE / 'UNIFICADAS' / 'ACTAS_UNIFICADAS.xlsx'
SALIDA = BASE / 'EXPORTACIONES'
HOJA = 'ACTAS_UNIFICADAS'
MESES = ['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre']


def numero_acta(valor):
    try:
        n = float(str(valor).strip())
        return int(n) if n.is_integer() and n > 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


def fecha_estado(celda, epoch):
    valor = celda.value
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    if isinstance(valor, (int, float)) and celda.is_date:
        try:
            f = from_excel(valor, epoch)
            return f.date() if isinstance(f, datetime) else None
        except (ValueError, OverflowError):
            return None
    if isinstance(valor, str):
        for formato in ('%d/%m/%Y', '%Y-%m-%d', '%d/%m/%Y %H:%M:%S', '%Y-%m-%d %H:%M:%S'):
            try:
                return datetime.strptime(valor.strip(), formato).date()
            except ValueError:
                pass
    return None


def validar(ws):
    encabezados = [c.value for c in next(ws.iter_rows(min_row=1, max_row=1, max_col=32))]
    if ws.max_column != 32 or any(not isinstance(x, str) or not x.strip() for x in encabezados):
        raise ValueError('Se esperaban exactamente 32 columnas con encabezados en A:AF.')
    if len(set(x.casefold() for x in encabezados)) != 32:
        raise ValueError('Hay encabezados duplicados.')
    if encabezados[6].strip().lower() != 'acta' or encabezados[8].strip().lower() != 'fecha_estado':
        raise ValueError('No coinciden los encabezados esperados en G e I.')
    return encabezados


def catalogo(ws, epoch):
    actas, periodos = Counter(), Counter()
    sin_fecha = sin_acta = 0
    for fila in ws.iter_rows(min_row=2, max_col=32):
        if all(c.value is None for c in fila):
            continue
        a, f = numero_acta(fila[6].value), fecha_estado(fila[8], epoch)
        if a is None: sin_acta += 1
        else: actas[a] += 1
        if f is None: sin_fecha += 1
        else: periodos[(f.year, f.month)] += 1
    return actas, periodos, sin_fecha, sin_acta


def exportar(ws, epoch, encabezados, modo, acta=None, anio=None, mes=None, destino=SALIDA):
    def conjunto(v):
        return {v} if isinstance(v, int) else set(v or [])
    aa, yy, mm = map(conjunto, (acta, anio, mes))
    def etiqueta(v, ancho=1):
        return '_'.join(str(n).zfill(ancho) for n in sorted(v))
    if modo == 'acta' and aa and min(aa) > 0:
        nombre = f'ACTA_{etiqueta(aa)}.xlsx'
    elif modo == 'mes' and yy and mm and min(mm) >= 1 and max(mm) <= 12:
        nombre = f'ACTAS_{etiqueta(yy)}_{etiqueta(mm, 2)}.xlsx'
    elif modo == 'anio' and yy:
        nombre = f'ACTAS_{etiqueta(yy)}.xlsx'
    elif modo == 'todo':
        nombre = 'ACTAS_HISTORICO.xlsx'
    else:
        raise ValueError('Filtro incorrecto.')
    destino = Path(destino)
    archivo = destino / nombre
    if archivo.exists():
        raise FileExistsError(f'Ya existe {archivo}. Renombre el informe anterior antes de exportar.')
    libro = Workbook()
    libro.epoch = epoch
    hoja = libro.active
    hoja.title = HOJA
    hoja.append(encabezados)
    cantidad = 0
    for fila in ws.iter_rows(min_row=2, max_col=32):
        if all(c.value is None for c in fila):
            continue
        if modo == 'todo':
            incluir = True
        elif modo == 'acta':
            incluir = numero_acta(fila[6].value) in aa
        else:
            f = fecha_estado(fila[8], epoch)
            incluir = f is not None and f.year in yy and (modo == 'anio' or f.month in mm)
        if not incluir:
            continue
        cantidad += 1
        for j, origen in enumerate(fila, 1):
            celda = hoja.cell(cantidad + 1, j, origen.value)
            if origen.value is not None:
                celda.data_type = origen.data_type
                celda.number_format = origen.number_format
    if not cantidad:
        libro.close()
        raise ValueError('No hay registros para el filtro seleccionado.')
    tabla = Table(displayName='tbl_actas_unificadas', ref=f'A1:AF{cantidad+1}')
    tabla.tableStyleInfo = TableStyleInfo(name='TableStyleMedium2', showRowStripes=True)
    hoja.add_table(tabla)
    hoja.freeze_panes = 'A2'
    destino.mkdir(parents=True, exist_ok=True)
    fd, temporal = tempfile.mkstemp(suffix='.xlsx', dir=destino)
    os.close(fd)
    try:
        libro.save(temporal)
        # Publicacion exclusiva: nunca reemplazar un informe existente.
        with open(temporal, 'rb') as entrada:
            with archivo.open('xb') as salida:
                try:
                    import shutil
                    shutil.copyfileobj(entrada, salida)
                except BaseException:
                    salida.close()
                    archivo.unlink(missing_ok=True)
                    raise
    finally:
        libro.close()
        Path(temporal).unlink(missing_ok=True)
    return archivo, cantidad


def seleccionar(mensaje, disponibles):
    disponibles = set(disponibles)
    while True:
        texto = input(mensaje + ' (separados por coma, T = todos): ').strip()
        if texto.upper() == 'T' and disponibles:
            return disponibles
        try:
            valores = {int(x.strip()) for x in texto.split(',')}
            if valores and valores <= disponibles:
                return valores
        except ValueError:
            pass
        print('Seleccion incorrecta. Utilice los valores disponibles.')


def main():
    print('=== EXPORTAR INFORME ESPECIFICO ===')
    print(f'Fuente: {FUENTE}')
    if not FUENTE.is_file():
        raise FileNotFoundError(FUENTE)
    libro = load_workbook(FUENTE, read_only=True, data_only=True)
    try:
        ws = libro[HOJA]
        encabezados = validar(ws)
        actas, periodos, sin_fecha, sin_acta = catalogo(ws, libro.epoch)
        print(f'Registros sin fecha valida: {sin_fecha}; sin acta valida: {sin_acta}')
        print('1. Por una o varias actas\n2. Por meses y anios\n3. Por uno o varios anios completos\n4. Todo el historico\n0. Salir')
        opcion = input('Seleccione: ').strip()
        if opcion == '0': return
        if opcion == '1':
            print('Actas disponibles:', ', '.join(map(str, sorted(actas))))
            args = dict(modo='acta', acta=seleccionar('Actas', actas))
        elif opcion in ('2','3'):
            anios = {a for a,m in periodos}
            print('Anios disponibles:', ', '.join(map(str, sorted(anios))))
            a = seleccionar('Anios', anios)
            if opcion == '2':
                meses = sorted({m for y,m in periodos if y in a})
                print('Meses disponibles:', ', '.join(f'{m}: {MESES[m-1]}' for m in meses))
                m = seleccionar('Meses', meses)
                print('Periodos existentes seleccionados:', ', '.join(f'{y}-{n:02d}' for y,n in sorted(periodos) if y in a and n in m))
                args = dict(modo='mes', anio=a, mes=m)
            else: args = dict(modo='anio', anio=a)
        elif opcion == '4':
            args = dict(modo='todo')
        else: raise ValueError('Opcion incorrecta.')
        archivo, cantidad = exportar(ws, libro.epoch, encabezados, **args)
        print(f'EXPORTACION CORRECTA: {cantidad:,} registros, 32 columnas.\n{archivo}')
    finally:
        libro.close()


if __name__ == '__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt) as error:
        print(f'ERROR: {error}')
        raise SystemExit(1)
