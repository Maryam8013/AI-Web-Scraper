from dotenv import load_dotenv
from flask import Flask, render_template, request, send_file
from scraper import scrape_page
from ai_engine import extract_product_data
from shopify_export import to_shopify_csv

load_dotenv()

app = Flask(__name__)

@app.route("/", methods=["GET", "POST"])
def index():

    if request.method == "POST":

        url = request.form["url"]

        page = scrape_page(url)

        product = extract_product_data(page["text"], page["html"], url)

        file = to_shopify_csv(product)

        return send_file(file, as_attachment=True)

    return render_template("index.html")


if __name__ == "__main__":
    app.run(debug=True)
