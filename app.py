import os
from flask import Flask, render_template, request, redirect, url_for, session, flash
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-production')
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///commute_carbon.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)

# ---------- Models ----------
class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    credits = db.Column(db.Integer, default=100)
    items = db.relationship('Item', backref='seller', lazy=True)

class Item(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=True)
    route = db.Column(db.String(300), nullable=False)  # e.g. "Campus A to Campus B"
    transit_mode = db.Column(db.String(50), nullable=False)  # carpool, bike, transit, walk
    carbon_savings = db.Column(db.Float, nullable=False)  # kg CO2 saved
    seats_available = db.Column(db.Integer, default=1)
    price_credits = db.Column(db.Integer, default=1)  # fake currency
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    sold = db.Column(db.Boolean, default=False)
    buyer_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    seller_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    interests = db.relationship('Interest', backref='item', lazy=True)

class Interest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    item_id = db.Column(db.Integer, db.ForeignKey('item.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

with app.app_context():
    db.create_all()

# ---------- Helpers ----------
def get_current_user():
    user_id = session.get('user_id')
    if user_id:
        return User.query.get(user_id)
    return None

# ---------- Routes ----------
@app.route('/')
def index():
    user = get_current_user()
    search = request.args.get('search', '')
    mode_filter = request.args.get('mode', '')
    query = Item.query.filter_by(sold=False)
    if search:
        query = query.filter(Item.title.contains(search) | Item.route.contains(search))
    if mode_filter:
        query = query.filter_by(transit_mode=mode_filter)
    items = query.order_by(Item.created_at.desc()).all()
    # Leaderboard: top sellers by total carbon savings
    leaderboard = db.session.query(
        User.username,
        db.func.sum(Item.carbon_savings).label('total_savings')
    ).join(Item, User.id == Item.seller_id).group_by(User.id).order_by(db.desc('total_savings')).limit(10).all()
    return render_template('index.html', items=items, user=user, search=search, mode_filter=mode_filter, leaderboard=leaderboard)

@app.route('/items/<int:item_id>')
def item_detail(item_id):
    user = get_current_user()
    item = Item.query.get_or_404(item_id)
    return render_template('item.html', item=item, user=user)

@app.route('/post', methods=['GET', 'POST'])
def post_item():
    user = get_current_user()
    if not user:
        flash('You must be logged in to post a listing.')
        return redirect(url_for('login'))
    if request.method == 'POST':
        title = request.form['title']
        description = request.form['description']
        route = request.form['route']
        transit_mode = request.form['transit_mode']
        carbon_savings = float(request.form['carbon_savings'])
        seats_available = int(request.form['seats_available'])
        price_credits = int(request.form['price_credits'])
        item = Item(
            title=title,
            description=description,
            route=route,
            transit_mode=transit_mode,
            carbon_savings=carbon_savings,
            seats_available=seats_available,
            price_credits=price_credits,
            seller_id=user.id
        )
        db.session.add(item)
        db.session.commit()
        flash('Listing posted!')
        return redirect(url_for('index'))
    return render_template('post.html', user=user)

@app.route('/interest/<int:item_id>')
def express_interest(item_id):
    user = get_current_user()
    if not user:
        flash('Please log in first.')
        return redirect(url_for('login'))
    item = Item.query.get_or_404(item_id)
    if item.sold:
        flash('This listing is already sold.')
        return redirect(url_for('item_detail', item_id=item_id))
    # Check if already interested
    existing = Interest.query.filter_by(item_id=item_id, user_id=user.id).first()
    if not existing:
        interest = Interest(item_id=item_id, user_id=user.id)
        db.session.add(interest)
        db.session.commit()
        flash('You have expressed interest!')
    else:
        flash('You already expressed interest.')
    return redirect(url_for('item_detail', item_id=item_id))

@app.route('/buy/<int:item_id>')
def buy_item(item_id):
    user = get_current_user()
    if not user:
        flash('Please log in first.')
        return redirect(url_for('login'))
    item = Item.query.get_or_404(item_id)
    if item.sold:
        flash('Already sold.')
        return redirect(url_for('item_detail', item_id=item_id))
    if item.seller_id == user.id:
        flash('You cannot buy your own listing.')
        return redirect(url_for('item_detail', item_id=item_id))
    # Fake purchase: deduct credits from buyer, add to seller
    if user.credits < item.price_credits:
        flash('Not enough credits. You have ' + str(user.credits) + ' credits.')
        return redirect(url_for('item_detail', item_id=item_id))
    seller = User.query.get(item.seller_id)
    user.credits -= item.price_credits
    seller.credits += item.price_credits
    item.sold = True
    item.buyer_id = user.id
    db.session.commit()
    flash('Purchase successful! You bought the offset credits.')
    return redirect(url_for('item_detail', item_id=item_id))

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        existing = User.query.filter_by(username=username).first()
        if existing:
            flash('Username already taken.')
            return render_template('register.html')
        user = User(
            username=username,
            password_hash=generate_password_hash(password),
            credits=100
        )
        db.session.add(user)
        db.session.commit()
        session['user_id'] = user.id
        flash('Registered and logged in.')
        return redirect(url_for('index'))
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        user = User.query.filter_by(username=username).first()
        if user and check_password_hash(user.password_hash, password):
            session['user_id'] = user.id
            flash('Logged in.')
            return redirect(url_for('index'))
        flash('Invalid credentials.')
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.pop('user_id', None)
    flash('Logged out.')
    return redirect(url_for('index'))

if __name__ == '__main__':
    app.run(debug=True)
# nudge
# good enough
