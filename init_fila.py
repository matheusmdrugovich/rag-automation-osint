import openpyxl
from openpyxl.styles import Font, Alignment
from openpyxl.worksheet.datavalidation import DataValidation
from datetime import datetime
import os

def create_fila(file_path='fila_cnpjs.xlsx'):
    # Remove existing to recreate with proper content
    if os.path.exists(file_path):
        os.remove(file_path)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Fila OSINT"

    # Header
    headers = ['cnpj', 'nome_hint', 'situacao', 'nota', 'arquivo_nota', 'data', 'observacao']
    ws.append(headers)

    # Styling Header
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal='center')
    
    # Freeze Panes
    ws.freeze_panes = "A2"

    # Column Widths
    ws.column_dimensions['A'].width = 20
    ws.column_dimensions['B'].width = 25
    ws.column_dimensions['C'].width = 15
    ws.column_dimensions['D'].width = 10
    ws.column_dimensions['E'].width = 30
    ws.column_dimensions['F'].width = 15
    ws.column_dimensions['G'].width = 50

    # Format CNPJ column as Text (@) for data rows
    for r in range(2, 100):
        ws.cell(row=r, column=1).number_format = '@'

    # Example Line (Manual append instead of ws.append to ensure formatting)
    ws.cell(row=2, column=1, value='XXXXXXXXXXXXXX')
    ws.cell(row=2, column=2, value='Motorvol')
    ws.cell(row=2, column=3, value='exemplo')
    ws.cell(row=2, column=6, value=datetime.now().strftime('%Y-%m-%d'))
    ws.cell(row=2, column=7, value='Linha modelo (ignorar no --fila)')

    # Data Validation for 'situacao'
    dv = DataValidation(type="list", formula1='"novo,em_andamento,ja_existia,indexado,baixada,travado,erro,exemplo"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add('C2:C1000')

    wb.save(file_path)
    print(f"Arquivo {file_path} recriado com sucesso com dados de exemplo.")

if __name__ == "__main__":
    create_fila()
