import os
import queue
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from pypdf import PdfWriter

from monitoramento import _separar_se_for_lote
from separador_lote import separar_pdf_em_documentos
from utils.arquivo import renomear_com_retry


class FileRenameTests(unittest.TestCase):
    def test_default_rename_does_not_overwrite_destination(self):
        with tempfile.TemporaryDirectory() as pasta:
            origem = os.path.join(pasta, "origem.pdf")
            destino = os.path.join(pasta, "destino.pdf")
            with open(origem, "wb") as arquivo:
                arquivo.write(b"novo")
            with open(destino, "wb") as arquivo:
                arquivo.write(b"antigo")

            with self.assertRaises(FileExistsError):
                renomear_com_retry(origem, destino)

            self.assertTrue(os.path.exists(origem))
            with open(destino, "rb") as arquivo:
                self.assertEqual(arquivo.read(), b"antigo")

    def test_explicit_overwrite_replaces_destination(self):
        with tempfile.TemporaryDirectory() as pasta:
            origem = os.path.join(pasta, "origem.pdf")
            destino = os.path.join(pasta, "destino.pdf")
            with open(origem, "wb") as arquivo:
                arquivo.write(b"novo")
            with open(destino, "wb") as arquivo:
                arquivo.write(b"antigo")

            self.assertTrue(renomear_com_retry(origem, destino, substituir=True))

            self.assertFalse(os.path.exists(origem))
            with open(destino, "rb") as arquivo:
                self.assertEqual(arquivo.read(), b"novo")


class BatchSplitTests(unittest.TestCase):
    def _criar_pdf(self, caminho, paginas=2):
        writer = PdfWriter()
        for _ in range(paginas):
            writer.add_blank_page(width=612, height=792)
        with open(caminho, "wb") as arquivo:
            writer.write(arquivo)

    def test_original_survives_when_removal_fails(self):
        with tempfile.TemporaryDirectory() as pasta:
            origem = os.path.join(pasta, "lote.pdf")
            saida = os.path.join(pasta, "saida")
            self._criar_pdf(origem)

            with patch("separador_lote.agrupar_paginas_por_documento", return_value=[[0], [1]]):
                with patch("separador_lote.remover_com_retry", return_value=False):
                    with self.assertRaises(OSError):
                        separar_pdf_em_documentos(origem, saida, remover_original=True)

            self.assertTrue(os.path.exists(origem))
            self.assertFalse(any(nome.lower().endswith(".pdf") for nome in os.listdir(saida)))
            self.assertFalse(any(nome.startswith(".tmp_separando_") for nome in os.listdir(saida)))

    def test_concurrent_splits_reserve_distinct_minutas(self):
        with tempfile.TemporaryDirectory() as pasta:
            origem = os.path.join(pasta, "lote.pdf")
            saida = os.path.join(pasta, "saida")
            self._criar_pdf(origem)

            with patch("separador_lote.agrupar_paginas_por_documento", return_value=[[0]]):
                with ThreadPoolExecutor(max_workers=2) as executor:
                    resultados = list(
                        executor.map(
                            lambda _: separar_pdf_em_documentos(origem, saida),
                            range(2),
                        )
                    )

            caminhos = [caminho for resultado in resultados for caminho in resultado]
            self.assertEqual(len(caminhos), 2)
            self.assertEqual(len(set(caminhos)), 2)
            self.assertTrue(all(os.path.exists(caminho) for caminho in caminhos))

    def test_unrecognized_multipage_pdf_is_marked_for_review(self):
        class FakeWatcher:
            def __init__(self):
                self.motivo = None

            def _marcar_motivo_revisao(self, caminho, motivo):
                self.motivo = (caminho, motivo)

        with tempfile.TemporaryDirectory() as pasta:
            origem = os.path.join(pasta, "lote.pdf")
            watcher = FakeWatcher()
            fila = queue.Queue()

            with patch(
                "monitoramento.agrupar_paginas_por_documento",
                return_value=[[0, 1]],
            ):
                tratou = _separar_se_for_lote(origem, fila, watcher)

            self.assertTrue(tratou)
            self.assertEqual(fila.get_nowait(), origem)
            self.assertEqual(watcher.motivo[0], origem)
            self.assertIn("várias páginas", watcher.motivo[1])


if __name__ == "__main__":
    unittest.main()
