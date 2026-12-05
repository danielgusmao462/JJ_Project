"""Interface NiceGUI do acervo municipal, destinada ao uso local."""
import os
from datetime import date
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse
from nicegui import app, events, run, ui

from extract import DATE_FIELDS, FIELDS
from import_api import register_import_api
from service import ExtractionQueue
from storage import BUSY, MAX_PDF_BYTES, STATUS, Store

BASE = Path(__file__).resolve().parent
store = Store(os.getenv('DATA_DIR', str(BASE / 'data')))
queue = ExtractionQueue(
    store, api_key=os.getenv('LLM_API_KEY', ''), model=os.getenv('LLM_MODEL', ''),
    input_mode=os.getenv('LLM_INPUT_MODE', 'pdf'),
    response_format=os.getenv('LLM_RESPONSE_FORMAT', 'json_schema'),
)
register_import_api(app, queue)


def shutdown():
    queue.close()
    store.close()


app.on_shutdown(shutdown)


@app.get('/health')
def health():
    return {'status': 'ok'}


@app.get('/documentos/{document_id}/pdf')
def original_pdf(document_id: str, download: bool = False):
    try:
        document = store.get(document_id)
        path = store.path(document_id)
        if not path.exists():
            raise ValueError('Arquivo ausente.')
    except ValueError:
        raise HTTPException(status_code=404, detail='Documento não encontrado.') from None
    return FileResponse(path, media_type='application/pdf', filename=document['filename'],
                        content_disposition_type='attachment' if download else 'inline',
                        headers={'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'no-store'})


def display_date(value):
    return date.fromisoformat(value).strftime('%d/%m/%Y') if value else '—'


@ui.page('/')
def index():
    ui.add_css((BASE / 'assets' / 'style.css').read_text())
    ui.colors(primary='#176b57', secondary='#234d44', accent='#b98b41', positive='#176b57')
    with ui.header().classes('topbar'):
        with ui.row().classes('items-center gap-3'):
            ui.icon('account_balance', size='27px').classes('brand-icon')
            with ui.column().classes('gap-0'):
                ui.label('Acervo Municipal').classes('brand-name')
                ui.label('DOCUMENTOS ORGANIZADOS, INFORMAÇÃO ACESSÍVEL').classes('brand-caption')
        ui.space()
        ui.badge('LOCAL', color='grey-2', text_color='grey-8').props('outline').classes('local-badge')
        ui.button(icon='settings', on_click=lambda: config_dialog.open()).props('flat round color=grey-8').tooltip('Configuração da extração')

    with ui.dialog() as config_dialog, ui.card().classes('w-full max-w-xl p-7'):
        ui.label('Extração por inteligência artificial').classes('text-xl font-semibold')
        ui.label('Integração configurada' if queue.configured else 'Configuração pendente').classes('text-primary font-medium')
        ui.label('Defina LLM_API_KEY e LLM_MODEL da OpenRouter no arquivo .env do projeto. Depois execute docker compose up -d --force-recreate.').classes('text-slate-600')
        ui.label('Ao importar um PDF novo, as duas primeiras páginas ou seu texto são enviados automaticamente para extração quando a IA está configurada. Custos e tratamento dos dados dependem desse serviço.').classes('notice-text')
        ui.button('Fechar', on_click=config_dialog.close).props('flat')

    with ui.column().classes('workspace'):
        with ui.row().classes('w-full items-end justify-between gap-4'):
            with ui.column().classes('gap-1'):
                ui.label('SEU ARQUIVO DIGITAL').classes('eyebrow')
                ui.label('Cada documento, no seu lugar.').classes('page-title')
                ui.label('Importe, confira as informações e encontre o que precisa.').classes('subtitle')
            ui.button('Importar PDFs', icon='add', on_click=lambda: upload_dialog.open()).classes('primary-action')

        with ui.row().classes('metrics'):
            with ui.card().classes('metric'):
                ui.label('DOCUMENTOS').classes('metric-label')
                total_label = ui.label('0').classes('metric-value')
                ui.label('PDFs preservados no acervo').classes('metric-note')
            with ui.card().classes('metric'):
                ui.label('PARA CONFERIR').classes('metric-label')
                pending_label = ui.label('0').classes('metric-value amber')
                ui.label('Importados, pendentes ou com erro').classes('metric-note')
            with ui.card().classes('metric'):
                ui.label('REVISADOS').classes('metric-label')
                reviewed_label = ui.label('0').classes('metric-value green')
                ui.label('Informações conferidas por você').classes('metric-note')

        with ui.card().classes('archive-panel'):
            with ui.row().classes('w-full items-center justify-between'):
                ui.label('Biblioteca de documentos').classes('section-title')
                result_label = ui.label('').classes('text-sm text-slate-500')
            with ui.row().classes('filters'):
                search = ui.input('Buscar no acervo', placeholder='Credor, CPF/CNPJ, prefeitura ou arquivo').props('outlined clearable debounce=350').classes('search-field')
                status = ui.select({'': 'Todos os status', **STATUS}, value='', label='Situação').props('outlined').classes('status-field')
                start = ui.input('Data inicial').props('outlined type=date').classes('date-field')
                end = ui.input('Data final').props('outlined type=date').classes('date-field')
                ui.button(icon='filter_alt_off', on_click=lambda: clear_filters()).props('flat round color=grey-7').tooltip('Limpar filtros')
            ui.label('O período usa a data principal identificada no documento.').classes('text-xs text-slate-500')
            columns = [
                {'name': 'documento', 'label': 'DOCUMENTO', 'field': 'documento', 'align': 'left', 'sortable': True},
                {'name': 'credor', 'label': 'CREDOR', 'field': 'credor', 'align': 'left', 'sortable': True},
                {'name': 'prefeitura', 'label': 'PREFEITURA', 'field': 'prefeitura', 'align': 'left', 'sortable': True},
                {'name': 'data', 'label': 'DATA PRINCIPAL', 'field': 'data_iso', 'align': 'left', 'sortable': True},
                {'name': 'status', 'label': 'SITUAÇÃO', 'field': 'status_label', 'align': 'left', 'sortable': True},
                {'name': 'actions', 'label': '', 'field': 'id', 'align': 'right'},
            ]
            with ui.row().classes('selection-toolbar') as selection_toolbar:
                with ui.row().classes('items-center gap-2'):
                    ui.icon('check_circle_outline', size='18px')
                    selection_count = ui.label()
                ui.space()
                ui.button('Limpar seleção', on_click=lambda: clear_selection()).props('flat no-caps').classes('selection-clear')
                ui.button('Excluir', icon='delete_outline',
                          on_click=lambda: confirm_delete([row['id'] for row in table.selected])).props('flat no-caps').classes('selection-delete')
            table = ui.table(columns=columns, rows=[], row_key='id', pagination=12, selection='multiple').classes('document-table w-full').props('flat wrap-cells')
            selection_toolbar.bind_visibility_from(table, 'selected', backward=bool)
            selection_count.bind_text_from(table, 'selected',
                                           backward=lambda rows: f'{len(rows)} selecionado' + ('s' if len(rows) != 1 else ''))
            table.add_slot('body-cell-documento', '''<q-td :props="props"><div class="doc-title">{{ props.row.documento }}</div><div class="cell-note filename">{{ props.row.filename }}</div></q-td>''')
            table.add_slot('body-cell-credor', '''<q-td :props="props"><div class="creditor">{{ props.row.credor }}</div><div class="cell-note">{{ props.row.cnpj_cpf }}</div></q-td>''')
            table.add_slot('body-cell-data', '''<q-td :props="props"><div>{{ props.row.data_label }}</div><div class="cell-note">{{ props.row.tipo_data }}</div></q-td>''')
            table.add_slot('body-cell-status', '''<q-td :props="props"><span :class="'status-pill status-' + props.row.status">{{ props.row.status_label }}</span></q-td>''')
            table.add_slot('body-cell-actions', '''<q-td :props="props"><q-btn flat round dense icon="edit_note" color="primary" @click="$parent.$emit('review', props.row.id)"><q-tooltip>Conferir documento</q-tooltip></q-btn><q-btn flat round dense icon="download" color="grey-7" @click="$parent.$emit('download', props.row.id)"><q-tooltip>Baixar PDF</q-tooltip></q-btn><q-btn flat round dense icon="delete_outline" class="row-delete" aria-label="Excluir documento" :disable="['na_fila', 'extraindo'].includes(props.row.status)" @click="$parent.$emit('delete-document', props.row.id)"><q-tooltip>Excluir documento</q-tooltip></q-btn></q-td>''')
            with ui.column().classes('empty-state') as empty:
                ui.icon('folder_open', size='52px').classes('text-primary')
                empty_title = ui.label('Seu acervo começa aqui.').classes('text-xl font-semibold')
                empty_description = ui.label('Importe seus PDFs para organizar contratos, aditivos e pagamentos.').classes('text-slate-500 text-center')
                ui.button('Importar primeiros arquivos', icon='add', on_click=lambda: upload_dialog.open()).props('outline')
        with ui.row().classes('w-full justify-between text-xs text-slate-500'):
            ui.label('Seus arquivos originais são mantidos. A revisão humana confirma os dados.')
            ui.label('Acervo local · Revisão assistida')

    def refresh():
        docs = store.list(search.value or '', status.value or '', start.value or '', end.value or '')
        all_docs = store.list()
        total_label.set_text(str(len(all_docs)))
        reviewed_label.set_text(str(sum(d['status'] == 'revisado' for d in all_docs)))
        pending_label.set_text(str(sum(d['status'] != 'revisado' for d in all_docs)))
        result_label.set_text(f'{len(docs)} de {len(all_docs)} documentos')
        rows = []
        for doc in docs:
            f = doc['fields']
            rows.append({**doc, 'documento': ' '.join(filter(None, [f['tipo'], f['numero']])) or 'Aguardando identificação',
                         'credor': f['credor'] or 'Não identificado', 'cnpj_cpf': f['cnpj_cpf'] or '—',
                         'prefeitura': f['prefeitura'] or '—', 'data_iso': f['data_documento'] or '',
                         'data_label': display_date(f['data_documento']), 'tipo_data': f['tipo_data'] or '',
                         'status_label': STATUS[doc['status']]})
        # Apenas metadados necessários à tabela são enviados ao navegador.
        keys = {'id','documento','filename','credor','cnpj_cpf','prefeitura','data_iso','data_label','tipo_data','status','status_label','revision'}
        new_rows = [{k: v for k, v in row.items() if k in keys} for row in rows]
        if table.rows != new_rows:
            selected_ids = {row['id'] for row in table.selected}
            table.selected = [row for row in new_rows if row['id'] in selected_ids]
            table.rows = new_rows
            table.update()
        empty.set_visibility(not docs)
        table.set_visibility(bool(docs))
        empty_title.set_text('Nenhum resultado encontrado.' if all_docs else 'Seu acervo começa aqui.')
        empty_description.set_text('Tente outro termo ou limpe os filtros.' if all_docs else 'Importe seus PDFs para organizar contratos, aditivos e pagamentos.')

    def clear_selection():
        table.selected = []
        table.update()

    def confirm_delete(document_ids):
        if not document_ids:
            return
        try:
            documents = [store.get(key) for key in dict.fromkeys(document_ids)]
            if any(doc['status'] in BUSY for doc in documents):
                raise ValueError('Aguarde a extração dos documentos selecionados antes de excluir.')
        except ValueError as exc:
            ui.notify(str(exc), type='warning')
            refresh()
            return
        revisions = {doc['id']: doc['revision'] for doc in documents}
        with ui.dialog() as dialog, ui.card().classes('delete-dialog'):
            ui.icon('delete_outline', size='24px').classes('delete-dialog-icon')
            ui.label('Excluir documento?' if len(documents) == 1 else f'Excluir {len(documents)} documentos?').classes('delete-dialog-title')
            ui.label('Os arquivos e suas informações serão removidos do acervo. Esta ação não pode ser desfeita.').classes('delete-dialog-description')
            with ui.column().classes('delete-file-list'):
                for doc in documents:
                    with ui.row().classes('delete-file-row'):
                        ui.icon('description', size='18px')
                        ui.label(doc['filename']).classes('delete-file-name')

            async def delete():
                confirm.disable()
                try:
                    count = await run.io_bound(store.delete_many, revisions)
                    table.selected = []
                    ui.notify(f'{count} documento(s) excluído(s).', type='positive')
                except ValueError as exc:
                    ui.notify(str(exc), type='warning')
                except Exception:
                    ui.notify('Não foi possível concluir a exclusão. Confira o armazenamento e tente novamente.', type='negative')
                finally:
                    dialog.close()
                    refresh()

            with ui.row().classes('delete-dialog-actions'):
                ui.button('Manter documentos', on_click=dialog.close).props('flat no-caps').classes('delete-cancel')
                confirm = ui.button('Sim, excluir', on_click=delete).props('unelevated no-caps').classes('delete-confirm')
        dialog.on('hide', lambda: dialog.delete())
        dialog.open()

    def clear_filters():
        search.set_value('')
        status.set_value('')
        start.set_value('')
        end.set_value('')
        refresh()

    for control in [search, status, start, end]:
        control.on_value_change(lambda _: refresh())

    def download_document(e):
        document = store.get(e.args)
        ui.download(f'/documentos/{document["id"]}/pdf?download=true', filename=document['filename'])

    async def upload(e: events.UploadEventArguments):
        try:
            if e.file.size() > MAX_PDF_BYTES:
                raise ValueError('O limite é de 12 MB por PDF.')
            content = await e.file.read()
            doc, created, future = await run.io_bound(queue.import_and_queue, e.file.name, content)
            if not created:
                message, notification = 'já está no acervo; nenhuma nova extração foi iniciada.', 'info'
            elif future is not None:
                message, notification = 'importado e enviado para a fila de extração.', 'positive'
            else:
                message, notification = 'importado. Configure a IA para extrair pela tela de revisão.', 'warning'
            ui.notify(f'{doc["filename"]}: {message}', type=notification)
            refresh()
        except ValueError as exc:
            ui.notify(str(exc), type='negative')
        except OSError:
            ui.notify('Não foi possível gravar o PDF. Confira o espaço em disco e as permissões.', type='negative')

    with ui.dialog() as upload_dialog, ui.card().classes('w-full max-w-xl p-7'):
        ui.label('Importar documentos').classes('text-xl font-semibold')
        ui.label('Selecione ou arraste vários PDFs. Até 12 MB por arquivo.').classes('text-slate-500')
        ui.upload(multiple=True, auto_upload=True, on_upload=upload,
                  max_file_size=MAX_PDF_BYTES,
                  on_rejected=lambda: ui.notify('Envie somente PDFs de até 12 MB.', type='warning')).props('accept=.pdf').classes('w-full')
        ui.label('Ao importar, as duas primeiras páginas entram automaticamente na fila de análise por IA. O PDF completo fica preservado no acervo.').classes('notice-text')
        ui.button('Concluir', on_click=upload_dialog.close).props('flat')

    def review(document_id):
        doc = store.get(document_id)
        with ui.dialog().props('maximized') as dialog, ui.card().classes('review-shell'):
            with ui.row().classes('w-full items-center justify-between'):
                with ui.column().classes('gap-1'):
                    ui.label('CONFERÊNCIA DO DOCUMENTO').classes('eyebrow')
                    ui.label(doc['filename']).classes('text-xl font-semibold break-all')
                    ui.label(f'{doc["pages"]} páginas · {STATUS[doc["status"]]}').classes('text-slate-500 text-sm')
                ui.button(icon='close', on_click=dialog.close).props('flat round').tooltip('Fechar revisão')
            with ui.row().classes('review-columns'):
                with ui.column().classes('pdf-column'):
                    ui.element('iframe').props(f'src=/documentos/{document_id}/pdf title="PDF original"').classes('pdf-frame')
                    ui.link('Abrir PDF em outra aba', f'/documentos/{document_id}/pdf', new_tab=True)
                with ui.column().classes('fields-column'):
                    if doc['error']:
                        ui.label(doc['error']).classes('error-box')
                    if doc['status'] in BUSY:
                        ui.label('Extração em andamento. Você pode fechar esta tela e acompanhar pela biblioteca.').classes('notice-text')
                        ui.spinner(size='30px')
                    elif doc['status'] in {'importado', 'erro'}:
                        ui.label('Extraia as informações com IA ou preencha os campos manualmente.').classes('text-slate-600')
                        ui.label('A extração envia somente as duas primeiras páginas ou seu texto à IA. Confira também as demais páginas na revisão.').classes('text-xs text-slate-500')

                        def extract_document():
                            try:
                                queue.submit(document_id)
                                dialog.close()
                                refresh()
                                ui.notify('Documento na fila. Os dados ficarão disponíveis para revisão.', type='positive')
                            except ValueError as exc:
                                ui.notify(str(exc), type='warning')

                        button = ui.button('Extrair com IA', icon='auto_awesome', on_click=extract_document)
                        if not queue.configured:
                            button.disable()
                            ui.label('Configure a integração no .env para habilitar a extração.').classes('notice-text')
                    extraction = doc['extraction']
                    if extraction:
                        with ui.expansion('Evidências e observações da IA', icon='fact_check').classes('w-full evidence-panel'):
                            ui.label('Evidências da extração original; alterações manuais não modificam estes trechos.').classes('text-xs text-slate-500')
                            for alert in extraction['alertas']:
                                ui.label(alert).classes('notice-text')
                            candidates = extraction.get('identificacao', {}).get('candidatos', [])
                            if candidates:
                                ui.label('Identificações encontradas na capa').classes('text-sm font-medium')
                                for candidate in candidates:
                                    ui.label(candidate['trecho']).classes('text-xs text-slate-600 break-all')
                            for item in extraction['evidencias']:
                                with ui.column().classes('evidence-item gap-1'):
                                    ui.link(f'{FIELDS[item["campo"]]} · página {item["pagina"]}',
                                            f'/documentos/{document_id}/pdf#page={item["pagina"]}', new_tab=True)
                                    ui.label(item['trecho']).classes('text-sm text-slate-600')
                    controls = {}
                    with ui.grid(columns=2).classes('w-full fields-grid'):
                        for key, label in FIELDS.items():
                            if key == 'objeto':
                                control = ui.textarea(label, value=doc['fields'][key] or '').classes('col-span-2')
                            else:
                                control = ui.input(label, value=doc['fields'][key] or '')
                            control.props('outlined dense')
                            if key in DATE_FIELDS:
                                control.props('type=date')
                            if key == 'valor':
                                control.props('placeholder="1000.50" inputmode=decimal')
                            if doc['status'] in BUSY:
                                control.disable()
                            controls[key] = control
                    warnings = ui.column().classes('w-full gap-1')
                    reviewed = ui.checkbox('Conferi os dados com o PDF original.', value=doc['status'] == 'revisado')
                    ui.label('Para concluir a revisão, informe ao menos prefeitura, tipo e credor.').classes('text-xs text-slate-500')

                    def save():
                        try:
                            fields = {key: control.value for key, control in controls.items()}
                            updated = store.save(document_id, fields, doc['revision'], bool(reviewed.value))
                            dialog.close()
                            refresh()
                            ui.notify('Documento revisado.' if updated['status'] == 'revisado' else 'Rascunho salvo para revisão.', type='positive')
                        except ValueError as exc:
                            ui.notify(str(exc), type='negative')

                    with warnings:
                        for warning in store.warnings(doc):
                            ui.label(warning).classes('text-xs text-amber-800')
                    with ui.row().classes('w-full justify-end gap-2'):
                        ui.button('Cancelar', on_click=dialog.close).props('flat color=grey-7')
                        save_button = ui.button('Salvar informações', icon='check', on_click=save)
                        if doc['status'] in BUSY:
                            save_button.disable()
            dialog.on('hide', lambda: dialog.delete())
        dialog.open()

    table.on('review', lambda e: review(e.args))
    table.on('download', download_document)
    table.on('delete-document', lambda e: confirm_delete([e.args]))
    refresh()
    ui.timer(3, refresh)


def serve():
    ui.run(host=os.getenv('HOST', '127.0.0.1'), port=int(os.getenv('PORT', '8080')),
           title='Acervo Municipal', language='pt-BR', favicon='📁',
           reload=False, show=False)
