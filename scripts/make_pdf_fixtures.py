"""Developer-only fixture generation; requires reportlab, not part of runtime."""

from pathlib import Path
from reportlab.pdfgen import canvas

root = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "pdf"
root.mkdir(parents=True, exist_ok=True)
c = canvas.Canvas(str(root / "text.pdf"), pagesize=(400, 300))
for text in ("Agent Playground - page one", "Second page reference"):
    c.drawString(30, 250, text)
    c.showPage()
c.save()
c = canvas.Canvas(str(root / "blank.pdf"), pagesize=(400, 300))
c.showPage()
c.save()
c = canvas.Canvas(str(root / "encrypted.pdf"), encrypt="test-only-password")
c.drawString(30, 700, "Encrypted fixture")
c.showPage()
c.save()
(root / "damaged.pdf").write_bytes(b"%PDF-1.7\nbroken-test-fixture\n")
c = canvas.Canvas(str(root / "long.pdf"), pagesize=(600, 800), pageCompression=1)
c.setFont("Helvetica", 8)
for row in range(50):
    c.drawString(20, 780 - row * 14, "Bounded extraction fixture " + "a" * 55)
c.showPage()
c.save()
