import io
import unittest
import zipfile
from unittest.mock import patch

import document_support as documents


def hwpx_fixture(sections=None):
    sections = sections or {0: '<hp:p><hp:run><hp:t>한글 보고서</hp:t></hp:run></hp:p>'}
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/hwp+zip")
        for number, body in sections.items():
            archive.writestr(f"Contents/section{number}.xml",
                '<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
                'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">' + body + '</hs:sec>')
    return output.getvalue()


class DocumentSupportTests(unittest.TestCase):
    def test_only_current_explicit_document_word(self):
        for prompt in ("문서", "이 문서를 요약해 주세요", "문서 사진 읽어 주세요"):
            self.assertTrue(documents.document_requested(prompt))
        for prompt in ("사진 설명", "", "이것은 문서가 아닙니다", "문서로 처리하지 마세요"):
            self.assertFalse(documents.document_requested(prompt))

    def test_sections_numeric_order_tables_and_long_text(self):
        text = "긴 본문" * 6000
        content = hwpx_fixture({10: '<hp:p><hp:run><hp:t>마지막</hp:t></hp:run></hp:p>',
            2: '<hp:p><hp:run><hp:t>중간</hp:t></hp:run></hp:p>',
            0: f'<hp:p><hp:run><hp:t>{text}</hp:t></hp:run></hp:p>'
               '<hp:tbl><hp:tr><hp:tc><hp:p><hp:run><hp:t>항목</hp:t></hp:run></hp:p></hp:tc>'
               '<hp:tc><hp:p><hp:run><hp:t>금액 123</hp:t></hp:run></hp:p></hp:tc></hp:tr></hp:tbl>'})
        result = documents.hwpx_text(content)
        self.assertIn(text, result)
        self.assertLess(result.index("중간"), result.index("마지막"))
        self.assertEqual(result.count("금액 123"), 1)
        self.assertLess(result.index("항목"), result.index("금액 123"))
        self.assertTrue(documents.is_hwpx(content))

    def test_breaks_and_tabs(self):
        result = documents.hwpx_text(hwpx_fixture({0: '<hp:p><hp:run><hp:t>첫줄<hp:lineBreak/>둘째<hp:tab/>끝</hp:t></hp:run></hp:p>'}))
        self.assertIn("첫줄\n둘째\t끝", result)

    def test_corrupt_empty_generic_zip_and_dtd(self):
        generic = io.BytesIO()
        with zipfile.ZipFile(generic, "w") as archive:
            archive.writestr("note.txt", "not HWPX")
        for content in (b"PKbroken", generic.getvalue(), hwpx_fixture({0: ""})):
            with self.assertRaises(ValueError):
                documents.hwpx_text(content)
        self.assertFalse(documents.is_hwpx(generic.getvalue()))
        with self.assertRaises(ValueError):
            documents.hwpx_text(hwpx_fixture({0: '<!DOCTYPE x [<!ENTITY e "payload">]><hp:p>&e;</hp:p>'}))

    def test_expansion_entry_xml_and_text_limits(self):
        content = hwpx_fixture()
        for setting, limit in (("MAX_HWPX_ENTRIES", 1), ("MAX_HWPX_EXPANDED_BYTES", 10),
                               ("MAX_HWPX_XML_BYTES", 10), ("MAX_DOCUMENT_TEXT_BYTES", 1)):
            with self.subTest(setting=setting), patch.object(documents, setting, limit):
                with self.assertRaises(ValueError):
                    documents.hwpx_text(content)


if __name__ == "__main__":
    unittest.main()
