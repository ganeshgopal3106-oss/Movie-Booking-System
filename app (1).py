from flask import Flask, render_template, request, redirect, url_for, session
import mysql.connector
from datetime import date, datetime

app = Flask(__name__)
app.secret_key = 'secret_key_for_session' # Required to remember who is logged in

# Database Configuration
db_config = {
    'host': 'localhost',
    'user': 'root',
    'password': 'tiger',
    'database': 'moviedb'
}

# 0. HOME ROUTE (The New Landing Page)
@app.route('/')
def home():
    # Show the home page to EVERYONE, even if logged in
    return render_template('home.html')
# 1. Login Route (Now separate)
@app.route('/login', methods=['GET', 'POST'])
def login():
    error = None
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        
        conn = mysql.connector.connect(**db_config)
        cursor = conn.cursor(dictionary=True)
        
        # CHANGED: We now select 'is_admin' and 'cust_id' explicitly
        cursor.execute("SELECT cust_id, cust_name, password, is_admin FROM customer WHERE cust_name = %s", (username,))
        user = cursor.fetchone()
        
        cursor.close()
        conn.close()
        
        if user and user['password'] == password:
            session['user_id'] = user['cust_id']
            session['user_name'] = user['cust_name']
            
            # CRITICAL NEW LINE: Save admin status to session
            # using .get() ensures it defaults to False if the column is missing/null
            session['is_admin'] = user.get('is_admin', False) 
            
            return redirect(url_for('dashboard'))
        else:
            error = 'Invalid Username or Password'
            
    return render_template('login.html', error=error)

# 2. Dashboard Route (The new page)
@app.route('/dashboard')
def dashboard():
    if 'user_id' in session:
        conn = mysql.connector.connect(**db_config)
        cursor = conn.cursor(dictionary=True)
        
        # Fetch all movies
        cursor.execute("SELECT * FROM movie")
        movies = cursor.fetchall()
        
        cursor.close()
        conn.close()
        
        return render_template('dashboard.html', movies=movies, user_name=session['user_name'])
    else:
        return redirect(url_for('login')) # Kick them out if not logged in

# 3. Logout Route
@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

#4 Booking and Payment
# --- 1. MODIFIED BOOKING ROUTE (Connects to Payment) ---
# Updated Booking Route (With Dynamic Branch Selection)
# --- UPDATED BOOKING ROUTE (REAL DATABASE LOGIC) ---
@app.route('/book/<int:movie_id>', methods=['GET', 'POST'])
def book(movie_id):
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    conn = mysql.connector.connect(**db_config)
    cursor = conn.cursor(dictionary=True)
    error = None

    if request.method == 'POST':
        # 1. Get Data from the new form
        show_id = request.form['show_id']  # User selects a specific show, not just a date
        seats_requested = int(request.form['seats'])
        cust_id = session['user_id']
        
        # 2. CAPACITY CHECK (Crucial PDF Requirement)
        # Check if there are enough seats left for this show
        cursor.execute("SELECT available_seats, price, show_date, show_time, theatre_id FROM shows WHERE show_id = %s", (show_id,))
        show_data = cursor.fetchone()
        
        if show_data and show_data['available_seats'] >= seats_requested:
            # 3. Calculate Total Price
            total_price = show_data['price'] * seats_requested
            
            # 4. Create Reservation (Now linked to show_id)
            # We explicitly save show_date/time too for easier history viewing
            insert_query = """
                INSERT INTO reservation (cust_id, movie_id, theatre_id, show_id, show_date, show_time, seat_count, status) 
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'Pending')
            """
            cursor.execute(insert_query, (
                cust_id, movie_id, show_data['theatre_id'], show_id, 
                show_data['show_date'], show_data['show_time'], seats_requested
            ))
            res_id = cursor.lastrowid
            
            # 5. DEDUCT SEATS (Real-time inventory management)
            update_seats = "UPDATE shows SET available_seats = available_seats - %s WHERE show_id = %s"
            cursor.execute(update_seats, (seats_requested, show_id))
            
            conn.commit()
            cursor.close()
            conn.close()
            return redirect(url_for('payment', res_id=res_id))
            
        else:
            error = f"Sorry! Only {show_data['available_seats']} seats remaining for this show."

    # --- GET REQUEST: FETCH SHOWS ---
    # 1. Get Movie Info
    cursor.execute("SELECT * FROM movie WHERE movie_id = %s", (movie_id,))
    movie = cursor.fetchone()
    
    # 2. Get Real Schedules for this movie
    # Joins tables to get Branch Name and Theatre Name nicely
    shows_query = """
        SELECT s.show_id, s.show_date, s.show_time, s.price, s.available_seats, t.theatre_name, b.branch_name 
        FROM shows s
        JOIN theatre t ON s.theatre_id = t.theatre_id
        JOIN branch b ON t.branch_id = b.branch_id
        WHERE s.movie_id = %s AND s.show_date >= CURDATE()
        ORDER BY s.show_date, s.show_time
    """
    cursor.execute(shows_query, (movie_id,))
    available_shows = cursor.fetchall()
    
    cursor.close()
    conn.close()
    
    return render_template('booking.html', movie=movie, shows=available_shows, error=error)

# --- 2. PAYMENT ROUTE (Credit Card / UPI) ---
@app.route('/payment/<int:res_id>', methods=['GET', 'POST'])
def payment(res_id):
    if 'user_id' not in session:
        return redirect(url_for('login'))

    conn = mysql.connector.connect(**db_config)
    cursor = conn.cursor(dictionary=True)

    # Fetch details to calculate total price
    query = """
        SELECT r.seat_count, m.price, m.title
        FROM reservation r
        JOIN movie m ON r.movie_id = m.movie_id
        WHERE r.res_id = %s
    """
    cursor.execute(query, (res_id,))
    data = cursor.fetchone()
    
    # Calculate Total
    total_price = data['seat_count'] * float(data['price'])

    if request.method == 'POST':
        method = request.form['payment_method']
        cust_id = session['user_id']
        
        # 1. Save Transaction
        insert_trans = """
            INSERT INTO transaction (res_id, cust_id, amount, status, payment_method) 
            VALUES (%s, %s, %s, 'Success', %s)
        """
        cursor.execute(insert_trans, (res_id, cust_id, total_price, method))
        
        # 2. Confirm Reservation
        update_query = "UPDATE reservation SET status = 'Confirmed' WHERE res_id = %s"
        cursor.execute(update_query, (res_id,))
        conn.commit()
        
        # 3. FETCH TICKET DETAILS (New Step)
        # We need this data to show the fancy ticket
        ticket_query = """
            SELECT m.title, m.image_url, t.theatre_name, b.branch_name, r.show_date, r.show_time, r.seat_count, r.res_id
            FROM reservation r
            JOIN movie m ON r.movie_id = m.movie_id
            JOIN theatre t ON r.theatre_id = t.theatre_id
            JOIN branch b ON t.branch_id = b.branch_id
            WHERE r.res_id = %s
        """
        cursor.execute(ticket_query, (res_id,))
        ticket_data = cursor.fetchone()
        
        cursor.close()
        conn.close()
        
        # 4. Render the new Ticket Page
        return render_template('ticket.html', ticket=ticket_data)

    cursor.close()
    conn.close()
    
    return render_template('payment.html', res_id=res_id, total_price=total_price, movie_title=data['title'])
# 5. My Bookings Route
# --- USER: MY BOOKINGS (History) ---
@app.route('/my_bookings')
def my_bookings():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    conn = mysql.connector.connect(**db_config)
    cursor = conn.cursor(dictionary=True)
    
    # Updated Query: Joins Reservation + Movie + Theatre + Shows + Transaction
    query = """
        SELECT 
            r.res_id, r.seat_count, r.status, r.show_date, r.show_time,
            m.title, m.image_url,
            t.theatre_name,
            tr.amount, tr.res_id as is_paid
        FROM reservation r
        JOIN movie m ON r.movie_id = m.movie_id
        JOIN theatre t ON r.theatre_id = t.theatre_id
        LEFT JOIN transaction tr ON r.res_id = tr.res_id
        WHERE r.cust_id = %s
        ORDER BY r.res_id DESC
    """
    cursor.execute(query, (session['user_id'],))
    bookings = cursor.fetchall()
    
    cursor.close()
    conn.close()
    
    return render_template('my_bookings.html', bookings=bookings)

# 6. Registration Route
@app.route('/register', methods=['GET', 'POST'])
def register():
    error = None
    if request.method == 'POST':
        # 1. Get all data from the form
        name = request.form['cust_name']
        password = request.form['password']
        email = request.form['email']
        number = request.form['cust_number']
        age = request.form['cust_age']
        
        conn = mysql.connector.connect(**db_config)
        cursor = conn.cursor()

        # 2. Check if user already exists
        check_query = "SELECT * FROM customer WHERE cust_name = %s"
        cursor.execute(check_query, (name,))
        existing_user = cursor.fetchone()

        if existing_user:
            error = "User already exists! Try a different name."
        else:
            # 3. Insert ALL details into the customer table
            insert_query = """
                INSERT INTO customer (cust_name, email, cust_number, cust_age, password) 
                VALUES (%s, %s, %s, %s, %s)
            """
            cursor.execute(insert_query, (name, email, number, age, password))
            conn.commit()
            
            cursor.close()
            conn.close()
            return redirect(url_for('login')) # Send to login page after success

        cursor.close()
        conn.close()

    return render_template('register.html', error=error)

# 7. ADMIN ROUTE: Add Movie
# --- ADMIN DASHBOARD ---
@app.route('/admin')
def admin():
    # Security: In a real app, check if session['user_id'] is an admin
    if 'user_id' not in session:
        return redirect(url_for('login'))
    return render_template('admin/dashboard.html')

# --- 1. UPDATED ADD MOVIE (With Metadata) ---
@app.route('/add_movie', methods=['GET', 'POST'])
def add_movie():
    if request.method == 'POST':
        title = request.form['title']
        description = request.form['description']
        image_url = request.form['image_url']
        price = request.form['price']
        
        # New Metadata Fields
        genre = request.form['genre']
        duration = request.form['duration']
        language = request.form['language']
        release_date = request.form['release_date']

        conn = mysql.connector.connect(**db_config)
        cursor = conn.cursor()
        
        # Updated Query to include new columns
        query = """
            INSERT INTO movie (title, description, image_url, price, genre, duration_min, language, release_date) 
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """
        cursor.execute(query, (title, description, image_url, price, genre, duration, language, release_date))
        conn.commit()
        cursor.close()
        conn.close()
        
        return redirect(url_for('admin')) # Go back to dashboard

    return render_template('admin/add_movie.html')

# --- 2. NEW: ADD SHOW TIMINGS (The Missing Module) ---
@app.route('/add_show', methods=['GET', 'POST'])
def add_show():
    conn = mysql.connector.connect(**db_config)
    cursor = conn.cursor(dictionary=True)

    if request.method == 'POST':
        movie_id = request.form['movie_id']
        theatre_id = request.form['theatre_id']
        show_date = request.form['show_date']
        show_time = request.form['show_time']
        price = request.form['price']
        
        # Default capacity (you can make this dynamic later)
        available_seats = 100 

        insert_query = """
            INSERT INTO shows (movie_id, theatre_id, show_date, show_time, price, available_seats)
            VALUES (%s, %s, %s, %s, %s, %s)
        """
        cursor.execute(insert_query, (movie_id, theatre_id, show_date, show_time, price, available_seats))
        conn.commit()
        return redirect(url_for('admin'))

    # Fetch Movies and Theatres for Dropdowns
    cursor.execute("SELECT * FROM movie")
    movies = cursor.fetchall()
    
    cursor.execute("SELECT * FROM theatre")
    theatres = cursor.fetchall()
    
    cursor.close()
    conn.close()
    
    return render_template('admin/add_show.html', movies=movies, theatres=theatres)

# --- ADMIN REPORTING: VIEW ALL BOOKINGS ---
@app.route('/view_bookings')
def view_bookings():
    # Security check (optional)
    if 'user_id' not in session: 
        return redirect(url_for('login'))

    conn = mysql.connector.connect(**db_config)
    cursor = conn.cursor(dictionary=True)

    # DBMS QUERY: Join 5 tables to get the complete picture
    # We join Reservation + Customer + Movie + Theatre + Transaction
    query = """
        SELECT 
            r.res_id, r.seat_count, r.status as res_status, r.show_date, r.show_time,
            c.cust_name, c.email,
            m.title,
            t.theatre_name,
            tr.amount, tr.payment_method, tr.transaction_date
        FROM reservation r
        JOIN customer c ON r.cust_id = c.cust_id
        JOIN movie m ON r.movie_id = m.movie_id
        JOIN theatre t ON r.theatre_id = t.theatre_id
        LEFT JOIN transaction tr ON r.res_id = tr.res_id
        ORDER BY r.res_id DESC
    """
    cursor.execute(query)
    bookings = cursor.fetchall()
    
    # Calculate Total Revenue (Report Feature)
    total_revenue = sum(b['amount'] for b in bookings if b['amount'])

    cursor.close()
    conn.close()
    return render_template('admin/view_bookings.html', bookings=bookings, revenue=total_revenue)

# --- ADMIN LOGIC: CANCEL BOOKING (Restores Seats) ---
@app.route('/delete_booking/<int:res_id>')
def delete_booking(res_id):
    conn = mysql.connector.connect(**db_config)
    cursor = conn.cursor(dictionary=True)

    # 1. Get details before deleting (We need show_id and seat_count)
    cursor.execute("SELECT show_id, seat_count FROM reservation WHERE res_id = %s", (res_id,))
    booking = cursor.fetchone()

    if booking:
        # 2. Restore the seats to the inventory (Critical DBMS Requirement)
        update_seats = "UPDATE shows SET available_seats = available_seats + %s WHERE show_id = %s"
        cursor.execute(update_seats, (booking['seat_count'], booking['show_id']))
        
        # 3. Delete the transaction and reservation
        cursor.execute("DELETE FROM transaction WHERE res_id = %s", (res_id,))
        cursor.execute("DELETE FROM reservation WHERE res_id = %s", (res_id,))
        conn.commit()

    cursor.close()
    conn.close()
    return redirect(url_for('view_bookings'))

# --- ADMIN: DELETE MOVIE (CASCADE DELETE) ---
@app.route('/delete_movie/<int:movie_id>')
def delete_movie(movie_id):
    # Security: Only Admin can delete
    if 'user_id' not in session or not session.get('is_admin'):
        return redirect(url_for('login'))

    conn = mysql.connector.connect(**db_config)
    cursor = conn.cursor()

    try:
        # 1. Delete Transactions linked to this movie's reservations
        # (We use a JOIN delete to find transactions via reservation)
        cursor.execute("""
            DELETE t FROM transaction t
            JOIN reservation r ON t.res_id = r.res_id
            WHERE r.movie_id = %s
        """, (movie_id,))

        # 2. Delete Reservations for this movie
        cursor.execute("DELETE FROM reservation WHERE movie_id = %s", (movie_id,))

        # 3. Delete Shows linked to this movie
        cursor.execute("DELETE FROM shows WHERE movie_id = %s", (movie_id,))

        # 4. Finally, delete the Movie itself
        cursor.execute("DELETE FROM movie WHERE movie_id = %s", (movie_id,))

        conn.commit()
    except Exception as e:
        print(f"Error deleting movie: {e}")
    finally:
        cursor.close()
        conn.close()

    return redirect(url_for('dashboard'))

if __name__ == '__main__':
    app.run(debug=True)