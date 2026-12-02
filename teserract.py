import pytesseract
from PIL import Image
# pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"  # PATH-da yoxdursa aç

pytesseract.pytesseract.tesseract_cmd = r"C:/Program Files/Tesseract-OCR/tesseract.exe"
img = Image.open("data/images/inv_01.png")
print(pytesseract.image_to_string(img, lang="aze+rus+eng", config="--psm 6"))