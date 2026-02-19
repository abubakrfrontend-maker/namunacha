#!/usr/bin/env python3
"""
Door Selling Company Telegram Bot
Built with aiogram 3.x
Single-file production-ready solution
"""

import asyncio
import logging
import sqlite3
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any
from contextlib import contextmanager

from aiogram import Bot, Dispatcher, F, Router
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove, ContentType, ErrorEvent
)
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.exceptions import TelegramAPIError

# =============================================================================
# CONFIGURATION - EDIT THESE VALUES
# =============================================================================
BOT_TOKEN = "8501995078:AAFHvejJM3vXcfQjPe1u9bixlrn7yzkwHUU"
ADMIN_IDS = [7203124812]

# =============================================================================
# LOGGING SETUP
# =============================================================================
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# =============================================================================
# DATABASE CLASS
# =============================================================================
class Database:
    def __init__(self, db_name: str = "doors_bot.db"):
        self.db_name = db_name
        self.init_db()
    
    @contextmanager
    def get_connection(self):
        conn = sqlite3.connect(self.db_name)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()
    
    def init_db(self):
        """Initialize database tables"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            
            # Products table
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS products (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    price REAL NOT NULL,
                    currency TEXT DEFAULT 'USD',
                    description TEXT,
                    material TEXT,
                    sizes TEXT,
                    category TEXT,
                    media_type TEXT DEFAULT 'photo',
                    media_file_id TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            
            # Check if currency column exists (migration)
            cursor.execute("PRAGMA table_info(products)")
            columns = [info[1] for info in cursor.fetchall()]
            if 'currency' not in columns:
                cursor.execute("ALTER TABLE products ADD COLUMN currency TEXT DEFAULT 'USD'")
                conn.commit()
                logger.info("Added currency column to products table")
            
            # Orders table
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    username TEXT,
                    product_id INTEGER,
                    product_name TEXT,
                    customer_name TEXT,
                    phone TEXT,
                    address TEXT,
                    comment TEXT,
                    status TEXT DEFAULT 'pending',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (product_id) REFERENCES products (id)
                )
            """)
            
            # Categories table
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS categories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT UNIQUE NOT NULL
                )
            """)
            
            # Check if location columns exist (migration)
            cursor.execute("PRAGMA table_info(orders)")
            order_columns = [info[1] for info in cursor.fetchall()]
            if 'location_lat' not in order_columns:
                cursor.execute("ALTER TABLE orders ADD COLUMN location_lat REAL")
                cursor.execute("ALTER TABLE orders ADD COLUMN location_long REAL")
                conn.commit()
                logger.info("Added location columns to orders table")

            # Users table (for broadcast)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    full_name TEXT,
                    joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            
            # Favorites table
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS favorites (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    product_id INTEGER NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (product_id) REFERENCES products (id),
                    UNIQUE(user_id, product_id)
                )
            """)
            
            conn.commit()
            logger.info("Database initialized successfully")
    
    # ============== CATEGORY METHODS ==============
    
    def get_categories(self) -> List[str]:
        """Get all unique categories"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            # Get from categories table
            cursor.execute("SELECT name FROM categories")
            cats = {row[0] for row in cursor.fetchall()}
            
            # Get from products (legacy)
            cursor.execute("SELECT DISTINCT category FROM products WHERE category IS NOT NULL")
            product_cats = {row[0] for row in cursor.fetchall()}
            
            return sorted(list(cats.union(product_cats)))
    
    def add_category(self, name: str) -> bool:
        """Add new category"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("INSERT INTO categories (name) VALUES (?)", (name,))
                conn.commit()
                return True
        except sqlite3.IntegrityError:
            return False

    def update_category(self, old_name: str, new_name: str) -> bool:
        """Update category name"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("UPDATE categories SET name = ? WHERE name = ?", (new_name, old_name))
                # Update products with this category
                cursor.execute("UPDATE products SET category = ? WHERE category = ?", (new_name, old_name))
                conn.commit()
                return True
        except sqlite3.IntegrityError:
            return False

    def delete_category(self, name: str) -> bool:
        """Delete category"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM categories WHERE name = ?", (name,))
            # Move products to 'Uncategorized'
            cursor.execute("UPDATE products SET category = 'Uncategorized' WHERE category = ?", (name,))
            conn.commit()
            return True



    # ============== ORDER METHODS ==============
    def create_order(self, order_data: Dict[str, Any]) -> int:
        """Create new order, return order_id"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO orders (user_id, username, product_id, product_name, customer_name, phone, address, comment, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending')
            """, (
                order_data['user_id'],
                order_data.get('username', ''),
                order_data.get('product_id'),
                order_data.get('product_name', ''),
                order_data['customer_name'],
                order_data['phone'],
                order_data['address'],
                order_data.get('comment', '')
            ))
            conn.commit()
            return cursor.lastrowid
    
    def get_order(self, order_id: int) -> Optional[Dict]:
        """Get order by ID"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM orders WHERE id = ?", (order_id,))
            row = cursor.fetchone()
            return dict(row) if row else None
    
    def update_order_status(self, order_id: int, status: str) -> bool:
        """Update order status"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE orders SET status = ? WHERE id = ?", (status, order_id))
            conn.commit()
            return cursor.rowcount > 0
    
    def get_orders_count(self, status: Optional[str] = None, today: bool = False) -> int:
        """Get orders count"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            query = "SELECT COUNT(*) FROM orders"
            params = []
            conditions = []
            
            if status:
                conditions.append("status = ?")
                params.append(status)
            
            if today:
                conditions.append("DATE(created_at) = DATE('now')")
            
            if conditions:
                query += " WHERE " + " AND ".join(conditions)
            
            cursor.execute(query, params)
            return cursor.fetchone()[0]
    
    def get_statistics(self) -> Dict[str, int]:
        """Get full statistics"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            
            # Total products
            cursor.execute("SELECT COUNT(*) FROM products")
            total_products = cursor.fetchone()[0]
            
            # Total orders
            cursor.execute("SELECT COUNT(*) FROM orders")
            total_orders = cursor.fetchone()[0]
            
            # Orders today
            cursor.execute("SELECT COUNT(*) FROM orders WHERE DATE(created_at) = DATE('now')")
            orders_today = cursor.fetchone()[0]
            
            # Pending orders
            cursor.execute("SELECT COUNT(*) FROM orders WHERE status = 'pending'")
            pending_orders = cursor.fetchone()[0]
            
            # Accepted orders
            cursor.execute("SELECT COUNT(*) FROM orders WHERE status = 'accepted'")
            accepted_orders = cursor.fetchone()[0]
            
            # Rejected orders
            cursor.execute("SELECT COUNT(*) FROM orders WHERE status = 'rejected'")
            rejected_orders = cursor.fetchone()[0]
            
            return {
                'total_products': total_products,
                'total_orders': total_orders,
                'orders_today': orders_today,
                'pending_orders': pending_orders,
                'accepted_orders': accepted_orders,
                'rejected_orders': rejected_orders
            }

    # ============== PRODUCT METHODS ==============
    
    def add_product(self, product_data: Dict[str, Any]) -> int:
        """Add new product, return product_id"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO products (name, price, currency, description, material, sizes, category, media_type, media_file_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                product_data.get('name', ''),
                product_data.get('price', 0),
                product_data.get('currency', 'USD'),
                product_data.get('description', ''),
                product_data.get('material', ''),
                product_data.get('sizes', ''),
                product_data.get('category', ''),
                product_data.get('media_type', 'photo'),
                product_data.get('media_file_id', '')
            ))
            conn.commit()
            return cursor.lastrowid
    
    def get_product(self, product_id: int) -> Optional[Dict]:
        """Get product by ID"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM products WHERE id = ?", (product_id,))
            row = cursor.fetchone()
            return dict(row) if row else None
    
    def get_all_products(self, limit: Optional[int] = None) -> List[Dict]:
        """Get all products"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                query = "SELECT * FROM products ORDER BY created_at DESC"
                if limit:
                    query += f" LIMIT {limit}"
                cursor.execute(query)
                rows = cursor.fetchall()
                products = []
                for row in rows:
                    try:
                        products.append(dict(row))
                    except Exception as e:
                        logger.error(f"Error converting row to dict: {e}")
                        continue
                return products
        except Exception as e:
            logger.error(f"Error getting all products: {e}", exc_info=True)
            return []
    
    def get_products_by_category(self, category: str, limit: Optional[int] = None) -> List[Dict]:
        """Get products by category"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                query = "SELECT * FROM products WHERE category = ? ORDER BY created_at DESC"
                if limit:
                    query += f" LIMIT {limit}"
                cursor.execute(query, (category,))
                rows = cursor.fetchall()
                products = []
                for row in rows:
                    try:
                        products.append(dict(row))
                    except Exception as e:
                        logger.error(f"Error converting row to dict: {e}")
                        continue
                return products
        except Exception as e:
            logger.error(f"Error getting products by category: {e}", exc_info=True)
            return []
    
    def update_product(self, product_id: int, updates: Dict[str, Any]) -> bool:
        """Update product fields"""
        if not updates:
            return False
        
        with self.get_connection() as conn:
            cursor = conn.cursor()
            set_clauses = []
            values = []
            
            for key, value in updates.items():
                set_clauses.append(f"{key} = ?")
                values.append(value)
            
            values.append(product_id)
            query = f"UPDATE products SET {', '.join(set_clauses)} WHERE id = ?"
            cursor.execute(query, values)
            conn.commit()
            return cursor.rowcount > 0
    
    def delete_product(self, product_id: int) -> bool:
        """Delete product"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM products WHERE id = ?", (product_id,))
            conn.commit()
            return cursor.rowcount > 0

    # ============== USER METHODS ==============
    
    def add_user(self, user_id: int, username: str, full_name: str):
        """Add or update user"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO users (user_id, username, full_name)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                full_name = excluded.full_name
            """, (user_id, username, full_name))
            conn.commit()
            
    def get_all_users(self) -> List[Dict]:
        """Get all users"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM users")
            return [dict(row) for row in cursor.fetchall()]
    
    # ============== FAVORITES METHODS ==============
    
    def add_favorite(self, user_id: int, product_id: int) -> bool:
        """Add product to favorites"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO favorites (user_id, product_id)
                    VALUES (?, ?)
                """, (user_id, product_id))
                conn.commit()
                return True
        except sqlite3.IntegrityError:
            return False
    
    def remove_favorite(self, user_id: int, product_id: int) -> bool:
        """Remove product from favorites"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM favorites WHERE user_id = ? AND product_id = ?", (user_id, product_id))
            conn.commit()
            return cursor.rowcount > 0
    
    def get_favorites(self, user_id: int) -> List[Dict]:
        """Get user's favorite products"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT p.* FROM products p
                INNER JOIN favorites f ON p.id = f.product_id
                WHERE f.user_id = ?
                ORDER BY f.created_at DESC
            """, (user_id,))
            return [dict(row) for row in cursor.fetchall()]
    
    def is_favorite(self, user_id: int, product_id: int) -> bool:
        """Check if product is in favorites"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT 1 FROM favorites WHERE user_id = ? AND product_id = ?", (user_id, product_id))
            return cursor.fetchone() is not None
    
    # ============== USER ORDERS METHODS ==============
    
    def get_user_orders(self, user_id: int) -> List[Dict]:
        """Get user's orders"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT * FROM orders
                WHERE user_id = ?
                ORDER BY created_at DESC
            """, (user_id,))
            return [dict(row) for row in cursor.fetchall()]
    
    def search_products(self, query: str, limit: int = 20) -> List[Dict]:
        """Search products by name"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT * FROM products
                WHERE name LIKE ? OR description LIKE ?
                ORDER BY created_at DESC
                LIMIT ?
            """, (f'%{query}%', f'%{query}%', limit))
            return [dict(row) for row in cursor.fetchall()]

# =============================================================================
# INITIALIZE DATABASE
# =============================================================================
db = Database()

# =============================================================================
# FSM STATES
# =============================================================================

class AddProductState(StatesGroup):
    category = State()
    media = State()
    name = State()
    currency = State()
    price = State()
    description = State()
    confirm = State()

class EditProductState(StatesGroup):
    select_product = State()
    select_field = State()
    new_value = State()
    confirm = State()

class AddCategoryState(StatesGroup):
    name = State()

class ManageCategoryState(StatesGroup):
    select_action = State()
    rename_select = State() 
    rename_input = State()
    delete_select = State()
    delete_confirm = State()

class DeleteProductState(StatesGroup):
    select_product = State()
    confirm = State()

class BroadcastState(StatesGroup):
    message = State()
    confirm = State()

class OrderState(StatesGroup):
    full_name = State()
    phone = State()
    address = State()
    comment = State()
    confirm = State()

class SearchState(StatesGroup):
    query = State()



# =============================================================================
# KEYBOARDS
# =============================================================================

def get_main_menu_keyboard(user_id: int) -> ReplyKeyboardMarkup:
    """Main menu keyboard"""
    buttons = [
        [KeyboardButton(text="🏠 Barcha Mahsulotlar"), KeyboardButton(text="📂 Kategoriyalar")],
        [KeyboardButton(text="🔍 Qidirish"), KeyboardButton(text="❤️ Sevimlilar")],
        [KeyboardButton(text="📋 Mening Buyurtmalarim"), KeyboardButton(text="📞 Bog'lanish")],
        [KeyboardButton(text="ℹ️ Biz Haqimizda")]
    ]
    
    if user_id in ADMIN_IDS:
        buttons.append([KeyboardButton(text="🔐 Admin Paneli")])
    
    return ReplyKeyboardMarkup(
        keyboard=buttons,
        resize_keyboard=True,
        input_field_placeholder="Tanlovni amalga oshiring..."
    )



def get_cancel_keyboard() -> ReplyKeyboardMarkup:
    """Cancel keyboard"""
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="❌ Bekor qilish")]],
        resize_keyboard=True
    )

def get_skip_cancel_keyboard() -> ReplyKeyboardMarkup:
    """Skip and Cancel keyboard"""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="⏭️ O'tkazib yuborish")],
            [KeyboardButton(text="❌ Bekor qilish")]
        ],
        resize_keyboard=True
    )

def get_currency_keyboard() -> ReplyKeyboardMarkup:
    """Currency selection keyboard"""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="💵 USD ($)"), KeyboardButton(text="🇺🇿 UZS (so'm)")],
            [KeyboardButton(text="❌ Bekor qilish")]
        ],
        resize_keyboard=True
    )

def get_back_cancel_keyboard() -> ReplyKeyboardMarkup:
    """Back and Cancel keyboard"""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="◀️ Orqaga"), KeyboardButton(text="❌ Bekor qilish")]
        ],
        resize_keyboard=True
    )

def get_phone_keyboard() -> ReplyKeyboardMarkup:
    """Phone number keyboard"""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📱 Telefon raqamni yuborish", request_contact=True)],
            [KeyboardButton(text="◀️ Orqaga"), KeyboardButton(text="❌ Bekor qilish")]
        ],
        resize_keyboard=True
    )

def get_address_keyboard() -> ReplyKeyboardMarkup:
    """Address keyboard with location request"""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📍 Lokatsiya yuborish", request_location=True)],
            [KeyboardButton(text="◀️ Orqaga"), KeyboardButton(text="❌ Bekor qilish")]
        ],
        resize_keyboard=True
    )

def get_category_management_keyboard() -> ReplyKeyboardMarkup:
    """Category management keyboard"""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="➕ Kategoriya Qo'shish"), KeyboardButton(text="✏️ Nomini O'zgartirish")],
            [KeyboardButton(text="❌ Kategoriyani O'chirish"), KeyboardButton(text="⬅️ Orqaga")],
            [KeyboardButton(text="🏠 Bosh Menyuga Qaytish")]
        ],
        resize_keyboard=True
    )

def get_admin_keyboard() -> ReplyKeyboardMarkup:
    """Admin panel keyboard"""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="➕ Mahsulot Qo'shish"), KeyboardButton(text="🗂 Kategoriyalarni Boshqarish")],
            [KeyboardButton(text="📢 Reklama Yuborish"), KeyboardButton(text="📊 Statistika")],
            [KeyboardButton(text="❌ Mahsulotni O'chirish"), KeyboardButton(text="✏️ Mahsulotni Tahrirlash")],
            [KeyboardButton(text="🏠 Bosh Menyuga Qaytish")]
        ],
        resize_keyboard=True
    )

def get_confirmation_keyboard() -> ReplyKeyboardMarkup:
    """Yes/No confirmation keyboard"""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="✅ Ha"), KeyboardButton(text="❌ Yo'q")],
            [KeyboardButton(text="◀️ Orqaga"), KeyboardButton(text="❌ Bekor qilish")]
        ],
        resize_keyboard=True
    )

def get_edit_fields_keyboard() -> ReplyKeyboardMarkup:
    """Edit product fields keyboard"""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📝 Nomi"), KeyboardButton(text="💰 Narxi")],
            [KeyboardButton(text="📄 Tavsif"), KeyboardButton(text="🖼️ Media")],
            [KeyboardButton(text="🔧 Material"), KeyboardButton(text="📏 O'lchamlari")],
            [KeyboardButton(text="📁 Kategoriya"), KeyboardButton(text="💵 Valyuta")],
            [KeyboardButton(text="◀️ Orqaga"), KeyboardButton(text="❌ Bekor qilish")]
        ],
        resize_keyboard=True
    )

def get_product_inline_keyboard(product_id: int, is_admin: bool = False, is_favorite: bool = False) -> InlineKeyboardMarkup:
    """Product inline keyboard"""
    buttons = [
        [InlineKeyboardButton(text="🛒 Buyurtma berish", callback_data=f"order:{product_id}")]
    ]
    
    # Favorite button
    favorite_text = "❌ Sevimlilardan olib tashlash" if is_favorite else "❤️ Sevimlilariga qo'shish"
    buttons.append([InlineKeyboardButton(text=favorite_text, callback_data=f"favorite:{product_id}")])
    
    if is_admin:
        buttons.append([
            InlineKeyboardButton(text="✏️ Tahrirlash", callback_data=f"edit:{product_id}"),
            InlineKeyboardButton(text="❌ O'chirish", callback_data=f"delete:{product_id}")
        ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_carousel_keyboard(category: str, index: int, total: int, product_id: int, is_favorite: bool = False) -> InlineKeyboardMarkup:
    """Carousel keyboard"""
    buttons = []
    
    # Navigation row
    nav_row = []
    
    # Previous button
    prev_idx = (index - 1) % total
    nav_row.append(InlineKeyboardButton(text="⬅️", callback_data=f"car_prod:{category}:{prev_idx}"))
    
    # Buy/Order button (Single Order)
    nav_row.append(InlineKeyboardButton(text="🛒 Buyurtma", callback_data=f"order:{product_id}"))
    
    # Next button
    next_idx = (index + 1) % total
    nav_row.append(InlineKeyboardButton(text="➡️", callback_data=f"car_prod:{category}:{next_idx}"))
    
    buttons.append(nav_row)
    
    # Favorite button
    favorite_text = "❌ Sevimlilardan olib tashlash" if is_favorite else "❤️ Sevimlilariga qo'shish"
    buttons.append([InlineKeyboardButton(text=favorite_text, callback_data=f"favorite:{product_id}")])
    
    # Back button only if not ALL category
    if category != "ALL":
        buttons.append([InlineKeyboardButton(text="📂 Kategoriyalarga Qaytish", callback_data="back_to_cats")])
    else:
        buttons.append([InlineKeyboardButton(text="🏠 Bosh Menyu", callback_data="back_to_main")])
    
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_favorites_carousel_keyboard(index: int, total: int, product_id: int) -> InlineKeyboardMarkup:
    """Favorites carousel keyboard (without admin buttons)"""
    buttons = []
    
    # Navigation row
    nav_row = []
    
    # Previous button
    if total > 1:
        prev_idx = (index - 1) % total
        nav_row.append(InlineKeyboardButton(text="⬅️", callback_data=f"car_fav:{prev_idx}"))
    
    # Buy/Order button
    nav_row.append(InlineKeyboardButton(text="🛒 Buyurtma", callback_data=f"order:{product_id}"))
    
    # Next button
    if total > 1:
        next_idx = (index + 1) % total
        nav_row.append(InlineKeyboardButton(text="➡️", callback_data=f"car_fav:{next_idx}"))
    
    buttons.append(nav_row)
    
    # Remove from favorites button
    buttons.append([InlineKeyboardButton(text="❌ Sevimlilardan olib tashlash", callback_data=f"favorite:{product_id}")])
    
    # Back to main menu
    buttons.append([InlineKeyboardButton(text="🏠 Bosh Menyu", callback_data="back_to_main")])
    
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_order_admin_keyboard(order_id: int) -> InlineKeyboardMarkup:
    """Order action keyboard for admin"""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Qabul qilish", callback_data=f"accept_order:{order_id}"),
                InlineKeyboardButton(text="❌ Rad etish", callback_data=f"reject_order:{order_id}")
            ]
        ]
    )


def get_categories_inline_keyboard() -> InlineKeyboardMarkup:
    """Categories inline keyboard"""
    categories = db.get_categories()
    buttons = []
    
    for category in categories:
        buttons.append([InlineKeyboardButton(text=category, callback_data=f"cat:{category}")])
    
    if not buttons:
        buttons.append([InlineKeyboardButton(text="Kategoriyalar mavjud emas", callback_data="noop")])
    
    return InlineKeyboardMarkup(inline_keyboard=buttons)

# =============================================================================
# BOT INITIALIZATION
# =============================================================================

bot = Bot(token=BOT_TOKEN)
storage = MemoryStorage()
dp = Dispatcher(storage=storage)

# =============================================================================
# HELPER FUNCTIONS
# =============================================================================

def format_price(price: float, currency: str) -> str:
    """Format price with currency"""
    try:
        # Ensure price is numeric
        if not isinstance(price, (int, float)):
            price = float(price) if price else 0
        
        if currency == 'USD':
            return f"${price:.2f}" if price % 1 != 0 else f"${int(price)}"
        else:
            # Format UZS with spaces (e.g., 100 000)
            return f"{int(price):,} so'm".replace(",", " ")
    except Exception as e:
        logger.error(f"Error formatting price: {e}, price={price}, currency={currency}")
        return "Narx ko'rsatilmagan"

def format_product_info(product: Dict) -> str:
    """Format product information for display"""
    try:
        # Safely get product fields with defaults
        name = product.get('name', 'Noma\'lum mahsulot')
        price = product.get('price', 0)
        currency = product.get('currency', 'USD')
        price_str = format_price(price, currency)
        
        # Build description section
        description = product.get('description', '') or ''
        if isinstance(description, str):
            description = description.strip()
        desc_text = description if description else "Tavsif ko'rsatilmagan"
        
        # Build material section (only if filled)
        material = product.get('material', '') or ''
        if isinstance(material, str):
            material = material.strip()
        
        # Build sizes section (only if filled)
        sizes = product.get('sizes', '') or ''
        if isinstance(sizes, str):
            sizes = sizes.strip()
        
        # Build info string
        info = f"""🔷 <b>{name}</b>

━━━━━━━━━━━━━━━━━━━━
💰 <b>Narxi:</b> {price_str}
━━━━━━━━━━━━━━━━━━━━

📄 <b>Tavsif:</b>
{desc_text}
"""
        
        # Add material only if it exists
        if material:
            info += f"\n🔧 <b>Material:</b> {material}"
        
        # Add sizes only if it exists
        if sizes:
            info += f"\n📏 <b>O'lchamlari:</b> {sizes}"
        
        return info
    except Exception as e:
        logger.error(f"Error formatting product info: {e}", exc_info=True)
        # Fallback to simple format
        name = product.get('name', 'Noma\'lum mahsulot')
        price = product.get('price', 0)
        currency = product.get('currency', 'USD')
        price_str = format_price(price, currency)
        return f"🔷 <b>{name}</b>\n\n💰 <b>Narxi:</b> {price_str}"

def format_order_summary(order_data: Dict) -> str:
    """Format order summary for confirmation"""
    product_info = ""
    if order_data.get('product_name'):
        product_info = f"🚪 <b>Mahsulot:</b> {order_data['product_name']}\n"
    
    comment = order_data.get('comment', '')
    comment_text = f"\n💬 <b>Izoh:</b> {comment}" if comment else ""
    
    return f"""
📋 <b>Buyurtma Tafsilotlari</b>

👤 <b>Ism:</b> {order_data.get('customer_name', 'N/A')}
� <b>Tel:</b> {order_data.get('phone', 'N/A')}
📍 <b>Manzil:</b> {order_data.get('address', 'N/A')}
{product_info}{comment_text}

✅ Ma'lumotlar to'g'rimi?
"""

def format_admin_order_notification(order: Dict) -> str:
    """Format order for admin notification"""
    product_info = f"🚪 <b>Mahsulot:</b> {order.get('product_name', 'N/A')} (ID: {order.get('product_id', 'N/A')})\n" if order.get('product_id') else ""
    
    comment = order.get('comment', '')
    comment_text = f"\n💬 <b>Izoh:</b> {comment}" if comment else ""
    
    return f"""
🆕 <b>YANGI BUYURTMA!</b>

🆔 <b>Buyurtma ID:</b> #{order['id']}
👤 <b>Mijoz:</b> {order['customer_name']}
📱 <b>Tel:</b> {order['phone']}
📍 <b>Manzil:</b> {order['address']}
{product_info}
🔗 <b>Username:</b> @{order.get('username', 'N/A')}
🆔 <b>User ID:</b> {order['user_id']}
🕐 <b>Vaqt:</b> {order.get('created_at', 'N/A')}{comment_text}
"""

# =============================================================================
# USER HANDLERS
# =============================================================================

@dp.message(CommandStart())
async def command_start(message: Message):
    """Start command"""
    try:
        user = message.from_user
        db.add_user(user.id, user.username, user.full_name)
    except Exception as e:
        logger.error(f"Failed to save user: {e}")
        
    await message.answer(
        f"👋 Assalomu alaykum, <b>{message.from_user.full_name}</b>!\n\n"
        f"🚪 <b>Namuna bot</b> botiga xush kelibsiz.\n"
        f"Bizning sifatli eshiklarimiz bilan tanishing va buyurtma bering.",
        reply_markup=get_main_menu_keyboard(message.from_user.id),
        parse_mode="HTML"
    )
@dp.message(F.text == "📂 Kategoriyalar")
async def show_categories(message: Message):
    """Show categories"""
    keyboard = get_categories_inline_keyboard()
    await message.answer("📂 <b>Mahsulotlar Kategoriyalari:</b>\n\nKategoriyani tanlang:", reply_markup=keyboard, parse_mode="HTML")

@dp.message(F.text == "🏠 Barcha Mahsulotlar")
async def show_all_products(message: Message):
    """Show all products in a global carousel"""
    try:
        await show_product_carousel(message, category="ALL", user_id=message.from_user.id)
    except Exception as e:
        logger.error(f"Error showing all products: {e}", exc_info=True)
        await message.answer(
            "❌ Xatolik yuz berdi. Iltimos, keyinroq urinib ko'ring.",
            reply_markup=get_main_menu_keyboard(message.from_user.id),
            parse_mode="HTML"
        )

@dp.message(F.text.startswith("🏠"))
async def main_menu(message: Message):
    """Return to main menu"""
    await message.answer("🏠 Bosh Menyu", reply_markup=get_main_menu_keyboard(message.from_user.id))

async def show_product_carousel(message: Message, category: str, index: int = 0, edit: bool = False, user_id: Optional[int] = None):
    """Show product in carousel view"""
    try:
        # Fetch products
        if category == "ALL":
            products = db.get_all_products(limit=100) # Fetch up to 100 for global carousel
            cat_display = "Barcha Mahsulotlar"
        else:
            products = db.get_products_by_category(category, limit=50)
            cat_display = category
        
        if not products:
            text = f"📭 <b>{cat_display}</b> bo'limida mahsulotlar topilmadi."
            if edit:
                await message.edit_text(text, parse_mode="HTML")
            else:
                await message.answer(text, parse_mode="HTML")
            return
        
        # Ensure index is within bounds
        total_products = len(products)
        if total_products == 0:
            text = f"📭 <b>{cat_display}</b> bo'limida mahsulotlar topilmadi."
            if edit:
                await message.edit_text(text, parse_mode="HTML")
            else:
                await message.answer(text, parse_mode="HTML")
            return
            
        index = index % total_products
        product = products[index]
        
        if not product:
            logger.error(f"Product at index {index} is None")
            if not edit:
                await message.answer(
                    "❌ Xatolik yuz berdi. Iltimos, keyinroq urinib ko'ring.",
                    reply_markup=get_main_menu_keyboard(user_id or (message.from_user.id if hasattr(message, 'from_user') else None)),
                    parse_mode="HTML"
                )
            return
    except Exception as e:
        logger.error(f"Error fetching products: {e}", exc_info=True)
        if not edit:
            await message.answer(
                "❌ Xatolik yuz berdi. Iltimos, keyinroq urinib ko'ring.",
                reply_markup=get_main_menu_keyboard(user_id or (message.from_user.id if hasattr(message, 'from_user') else None)),
                parse_mode="HTML"
            )
        return
    
    # Check if product is in favorites
    is_favorite = False
    if user_id:
        try:
            is_favorite = db.is_favorite(user_id, product['id'])
        except Exception as e:
            logger.error(f"Error checking favorite: {e}")
            is_favorite = False
    
    try:
        info = format_product_info(product)
        caption = f"({index + 1}/{total_products})\n{info}"
        keyboard = get_carousel_keyboard(category, index, total_products, product['id'], is_favorite)
    except Exception as e:
        logger.error(f"Error formatting product info: {e}", exc_info=True)
        info = f"🔷 <b>{product.get('name', 'N/A')}</b>\n\n💰 Narxi: {format_price(product.get('price', 0), product.get('currency', 'USD'))}"
        caption = f"({index + 1}/{total_products})\n{info}"
        keyboard = get_carousel_keyboard(category, index, total_products, product['id'], False)
    
    try:
        if edit:
            # When editing, we need to handle media changes carefully
            # InputMedia is needed to change specific media type
            from aiogram.types import InputMediaPhoto, InputMediaVideo
            
            media = None
            if product.get('media_file_id'):
                if product['media_type'] == 'video':
                    media = InputMediaVideo(media=product['media_file_id'], caption=caption, parse_mode="HTML")
                else:
                    media = InputMediaPhoto(media=product['media_file_id'], caption=caption, parse_mode="HTML")
            
            if media:
                await message.edit_media(media=media, reply_markup=keyboard)
            else:
                # Fallback if no media (shouldn't happen with new flow)
                await message.edit_text(caption, reply_markup=keyboard, parse_mode="HTML")
        else:
            # New message
            if product.get('media_file_id'):
                if product['media_type'] == 'video':
                    await message.answer_video(product['media_file_id'], caption=caption, parse_mode="HTML", reply_markup=keyboard)
                else:
                    await message.answer_photo(product['media_file_id'], caption=caption, parse_mode="HTML", reply_markup=keyboard)
            else:
                await message.answer(caption, reply_markup=keyboard, parse_mode="HTML")
                
    except Exception as e:
        logger.error(f"Carousel error: {e}", exc_info=True)
        # Identify if error is generic and try to recover
        if not edit:
            await message.answer(
                "❌ Xatolik yuz berdi. Iltimos, keyinroq urinib ko'ring.",
                reply_markup=get_main_menu_keyboard(user_id or message.from_user.id),
                parse_mode="HTML"
            )

@dp.callback_query(F.data.startswith("car_prod:"))
async def carousel_navigate_callback(callback: CallbackQuery):
    """Handle carousel navigation"""
    _, category, index = callback.data.split(":")
    await show_product_carousel(callback.message, category, int(index), edit=True, user_id=callback.from_user.id)
    await callback.answer()

@dp.callback_query(F.data == "back_to_cats")
async def back_to_cats_callback(callback: CallbackQuery):
    """Back to categories from carousel"""
    try:
        await callback.message.delete()
    except:
        pass
    await show_categories(callback.message)
    await callback.answer()

@dp.callback_query(F.data == "back_to_main")
async def back_to_main_callback(callback: CallbackQuery):
    """Back to main menu from carousel"""
    try:
        await callback.message.delete()
    except:
        pass
    await callback.message.answer(
        "🏠 Bosh Menyu",
        reply_markup=get_main_menu_keyboard(callback.from_user.id)
    )
    await callback.answer()

# Support legacy 'car:' callbacks if any
@dp.callback_query(F.data.startswith("car:"))
async def carousel_legacy_callback(callback: CallbackQuery):
    """Handle legacy carousel navigation"""
    _, category, index = callback.data.split(":")
    await show_product_carousel(callback.message, category, int(index), edit=True, user_id=callback.from_user.id)
    await callback.answer()

@dp.callback_query(F.data.startswith("cat:"))
async def category_callback(callback: CallbackQuery):
    """Handle category selection"""
    category = callback.data.split(":", 1)[1]
    # Delete category list message to clean up view
    try:
        await callback.message.delete()
    except:
        pass
    await show_product_carousel(callback.message, category, user_id=callback.from_user.id)
    await callback.answer()

@dp.callback_query(F.data == "delete_msg")
async def delete_msg_callback(callback: CallbackQuery):
    """Delete message"""
    try:
        await callback.message.delete()
    except:
        pass
    await callback.answer()

@dp.message(F.text == "🛒 Buyurtma")
async def start_order(message: Message, state: FSMContext):
    """Start order flow"""
    await state.clear()
    await message.answer(
        "🛒 <b>Buyurtma Berish</b>\n\n"
        "Siz:\n"
        "1. Mahsulotlarni ko'rib, '🛒 Buyurtma Berish' tugmasini bosishingiz mumkin\n"
        "2. Yoki umumiy buyurtma berishni davom ettirishingiz mumkin\n\n"
        "Davom ettirishni istaysizmi?",
        reply_markup=get_confirmation_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(OrderState.full_name)

@dp.message(OrderState.full_name, F.text == "✅ Ha")
async def order_start_yes(message: Message, state: FSMContext):
    """User wants to place order"""
    await message.answer(
        "👤 Iltimos, <b>To'liq Ismingizni</b> kiriting:",
        reply_markup=get_cancel_keyboard(),
        parse_mode="HTML"
    )

@dp.message(OrderState.full_name, F.text == "❌ Yo'q")
async def order_start_no(message: Message, state: FSMContext):
    """User doesn't want to place order"""
    await state.clear()
    await message.answer(
        "👍 Tushunarli! Avval mahsulotlarimizni ko'zdan kechiring.",
        reply_markup=get_main_menu_keyboard(message.from_user.id)
    )

@dp.message(OrderState.full_name, F.text == "❌ Bekor qilish")
async def cancel_order(message: Message, state: FSMContext):
    """Cancel order flow"""
    await state.clear()
    await message.answer(
        "❌ Buyurtma bekor qilindi.",
        reply_markup=get_main_menu_keyboard(message.from_user.id)
    )

@dp.message(OrderState.full_name)
async def order_full_name(message: Message, state: FSMContext):
    """Get full name"""
    if len(message.text) < 2:
        await message.answer("❌ Iltimos, to'g'ri ism kiriting (kamida 2 ta harf).")
        return
    
    await state.update_data(customer_name=message.text)
    await message.answer(
        "📱 Iltimos, <b>Telefon Raqamingizni</b> yuboring:",
        reply_markup=get_phone_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(OrderState.phone)

@dp.message(OrderState.phone, F.text == "◀️ Orqaga")
async def order_phone_back(message: Message, state: FSMContext):
    """Go back to full name"""
    await state.set_state(OrderState.full_name)
    await message.answer(
        "👤 Iltimos, <b>To'liq Ismingizni</b> kiriting:",
        reply_markup=get_cancel_keyboard(),
        parse_mode="HTML"
    )

@dp.message(OrderState.phone, F.contact)
async def order_phone_contact(message: Message, state: FSMContext):
    """Get phone from contact"""
    phone = message.contact.phone_number
    await state.update_data(phone=phone)
    await message.answer(
        "📍 Iltimos, <b>Manzilingizni</b> kiriting (ko'cha, shahar v.h.)\n"
        "Yoki <b>'📍 Lokatsiya yuborish'</b> tugmasini bosing:",
        reply_markup=get_address_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(OrderState.address)

@dp.message(OrderState.phone, ~F.text.in_({"◀️ Orqaga", "❌ Bekor qilish"}))
async def order_phone_text(message: Message, state: FSMContext):
    """Get phone from text"""
    phone = message.text.strip()
    if len(phone) < 5:
        await message.answer("❌ Iltimos, to'g'ri telefon raqam kiriting.")
        return
    
    await state.update_data(phone=phone)
    await message.answer(
        "📍 Iltimos, <b>Manzilingizni</b> kiriting (ko'cha, shahar v.h.)\n"
        "Yoki <b>'📍 Lokatsiya yuborish'</b> tugmasini bosing:",
        reply_markup=get_address_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(OrderState.address)

@dp.message(OrderState.address, F.text == "◀️ Orqaga")
async def order_address_back(message: Message, state: FSMContext):
    """Go back to phone"""
    await state.set_state(OrderState.phone)
    await message.answer(
        "📱 Iltimos, <b>Telefon Raqamingizni</b> yuboring:",
        reply_markup=get_phone_keyboard(),
        parse_mode="HTML"
    )

@dp.message(OrderState.address, F.text == "❌ Bekor qilish")
async def order_address_cancel(message: Message, state: FSMContext):
    """Cancel order"""
    await cancel_order(message, state)

@dp.message(OrderState.address, F.location)
async def order_address_location(message: Message, state: FSMContext):
    """Get address from location"""
    lat = message.location.latitude
    long = message.location.longitude
    
    # Create Google Maps link
    maps_link = f"https://www.google.com/maps?q={lat},{long}"
    address_text = f"📍 Lokatsiya: <a href='{maps_link}'>Xaritada ko'rish</a>"
    
    await state.update_data(address=address_text, location_lat=lat, location_long=long)
    await ask_for_comment(message, state)

@dp.message(OrderState.address, ~F.text.in_({"◀️ Orqaga", "❌ Bekor qilish", "⏭️ O'tkazib yuborish"}))
async def order_address_text(message: Message, state: FSMContext):
    """Get address from text"""
    if len(message.text) < 5:
        await message.answer("❌ Iltimos, to'g'ri manzil kiriting (kamida 5 ta belgi).")
        return
    
    await state.update_data(address=message.text, location_lat=None, location_long=None)
    await ask_for_comment(message, state)

async def ask_for_comment(message: Message, state: FSMContext):
    """Ask for comment"""
    await message.answer(
        "💬 Buyurtma bo'yicha <b>Izoh</b> qoldirasizmi? (Ixtiyoriy)\n"
        "Izoh yozing yoki 'O'tkazib yuborish' tugmasini bosing:",
        reply_markup=get_skip_cancel_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(OrderState.comment)

@dp.message(OrderState.comment, F.text == "⏭️ O'tkazib yuborish")
async def order_comment_skip(message: Message, state: FSMContext):
    """Skip comment"""
    await state.update_data(comment="")
    
    data = await state.get_data()
    await message.answer(
        format_order_summary(data),
        reply_markup=get_confirmation_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(OrderState.confirm)

@dp.message(OrderState.comment, F.text == "❌ Bekor qilish")
async def order_comment_cancel(message: Message, state: FSMContext):
    """Cancel order"""
    await cancel_order(message, state)

@dp.message(OrderState.comment)
async def order_comment_text(message: Message, state: FSMContext):
    """Get comment text and show confirm"""
    if message.text in ["◀️ Orqaga", "❌ Bekor qilish"]:
        return

    await state.update_data(comment=message.text)
    
    data = await state.get_data()
    await message.answer(
        format_order_summary(data),
        reply_markup=get_confirmation_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(OrderState.confirm)

@dp.message(OrderState.comment, F.text == "◀️ Orqaga")
async def order_comment_back(message: Message, state: FSMContext):
    """Go back to address"""
    await state.set_state(OrderState.address)
    await message.answer(
        "📍 Iltimos, <b>Manzilingizni</b> kiriting:",
        reply_markup=get_back_cancel_keyboard(),
        parse_mode="HTML"
    )

@dp.message(OrderState.comment, F.text == "❌ Bekor qilish")
async def order_comment_cancel(message: Message, state: FSMContext):
    """Cancel order"""
    await cancel_order(message, state)

@dp.message(OrderState.comment)
async def order_comment(message: Message, state: FSMContext):
    """Get comment"""
    comment = ""
    
    if message.text == "⏭️ O'tkazib yuborish":
        comment = ""
    elif message.text and message.text not in ["◀️ Orqaga", "❌ Bekor qilish"]:
        comment = message.text
    else:
        # Should be handled by other filters, but just in case
        return
        
    await state.update_data(comment=comment)
    
    data = await state.get_data()
    
    await message.answer(
        format_order_summary(data),
        reply_markup=get_confirmation_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(OrderState.confirm)

@dp.message(OrderState.confirm, F.text == "◀️ Orqaga")
async def order_confirm_back(message: Message, state: FSMContext):
    """Go back to comment"""
    await state.set_state(OrderState.comment)
    await message.answer(
        "💬 Buyurtma bo'yicha <b>Izoh</b> qoldirasizmi? (Ixtiyoriy)\n"
        "Izoh yozing yoki 'O'tkazib yuborish' tugmasini bosing:",
        reply_markup=ReplyKeyboardMarkup(
            keyboard=[
                [KeyboardButton(text="⏭️ O'tkazib yuborish")],
                [KeyboardButton(text="◀️ Orqaga"), KeyboardButton(text="❌ Bekor qilish")]
            ],
            resize_keyboard=True
        ),
        parse_mode="HTML"
    )

@dp.message(OrderState.confirm, F.text == "❌ Bekor qilish")
async def order_confirm_cancel(message: Message, state: FSMContext):
    """Cancel order"""
    await cancel_order(message, state)

@dp.message(OrderState.confirm, F.text == "✅ Ha")
async def order_confirm_yes(message: Message, state: FSMContext):
    """Confirm order"""
    data = await state.get_data()
    user_id = message.from_user.id
    
    # Single product order
    product_id = data.get('product_id')
    product = db.get_product(product_id)
    
    if not product:
        await message.answer("❌ Xatolik: Mahsulot topilmadi.", reply_markup=get_main_menu_keyboard(user_id))
        await state.clear()
        return

    order_data = {
        'user_id': user_id,
        'username': message.from_user.username or '',
        'customer_name': data['customer_name'],
        'phone': data['phone'],
        'address': data['address'],
        'comment': data.get('comment', ''),
        'product_id': product_id,
        'product_name': product['name']
    }
    
    try:
        order_id = db.create_order(order_data)

        # Notify Admins
        try:
            admin_text = f"""
🆕 <b>YANGI BUYURTMA #{order_id}</b>

👤 <b>Mijoz:</b> {order_data['customer_name']}
📞 <b>Tel:</b> {order_data['phone']}
📍 <b>Manzil:</b> {order_data['address']}
💬 <b>Izoh:</b> {order_data['comment']}

🚪 <b>Mahsulotlar:</b>
{order_data['product_name']}

@{order_data['username']}
"""
            for admin_id in ADMIN_IDS:
                try:
                    # If location is available, send it too
                    if data.get('location_lat'):
                        await bot.send_location(chat_id=admin_id, latitude=data['location_lat'], longitude=data['location_long'])

                    await bot.send_message(
                        admin_id,
                        admin_text,
                        reply_markup=get_order_admin_keyboard(order_id),
                        parse_mode="HTML"
                    )
                except Exception as admin_err:
                    logger.error(f"Failed to notify admin {admin_id}: {admin_err}")
        except Exception as e:
            logger.error(f"Order notification process error: {e}")
        
        await message.answer(
            f"✅ <b>Buyurtmangiz qabul qilindi!</b>\n\n"
            f"Buyurtma raqami: <code>#{order_id}</code>\n"
            f"Tez orada operatorlarimiz siz bilan bog'lanishadi.",
            reply_markup=get_main_menu_keyboard(message.from_user.id),
            parse_mode="HTML"
        )
    except Exception as e:
        logger.error(f"Failed to create order: {e}")
        await message.answer(
            "❌ Buyurtma berishda xatolik yuz berdi. Iltimos, qaytadan urinib ko'ring.",
            reply_markup=get_main_menu_keyboard(message.from_user.id)
        )
    
    await state.clear()

@dp.message(OrderState.confirm, F.text == "❌ Yo'q")
async def order_confirm_no(message: Message, state: FSMContext):
    """User doesn't confirm order"""
    await message.answer(
        "❌ Buyurtma bekor qilindi. Istalgan vaqtda qaytadan boshlashingiz mumkin.",
        reply_markup=get_main_menu_keyboard(message.from_user.id)
    )
    await state.clear()

@dp.message(F.text == "📞 Bog'lanish")
async def show_contact(message: Message, state: FSMContext):
    """Show contact information"""
    await state.clear()
    await message.answer(
        "📞 <b>Biz Bilan Bog'lanish</b>\n\n"
        "🏢 <b>Namuna bot</b>\n"
        "📍 Manzil: Toshkent sh., Chilonzor tumani\n"
        "📱 Tel: +998 (90) 123-45-67\n"
        "📧 Email: info@brendeshiklari.uz\n\n"
        "🕐 Ish vaqti:\n"
        "Dush-Shan: 9:00 - 18:00\n"
        "Yak: Dam olish kuni",
        reply_markup=get_main_menu_keyboard(message.from_user.id),
        parse_mode="HTML"
    )

@dp.message(F.text == "ℹ️ Biz Haqimizda")
async def show_about(message: Message, state: FSMContext):
    """Show about company"""
    await state.clear()
    await message.answer(
        "ℹ️ <b>Bizning Kompaniya Haqida</b>\n\n"
        "🏢 <b>Namuna bot</b> - Sizning ishonchli hamkoringiz\n\n"
        "Biz xonadonlar va ofislar uchun yuqori sifatli eshiklarni yetkazib berishga ixtisoslashganmiz.\n\n"
        "✨ <b>Nega aynan biz?</b>\n"
        "• Yuqori sifatli materiallar\n"
        "• Keng turdagi dizaynlar\n"
        "• Professional o'rnatish xizmati\n"
        "• Hamyonbop narxlar\n"
        "• Barcha mahsulotlarga kafolat\n"
        "• A'lo darajadagi mijozlarga xizmat ko'rsatish\n"
        "• Ichki eshiklar (MDF, Shpon)\n"
        "• Kirish eshiklari (Temir)\n"
        "• Ikki tabaqali eshiklar\n"
        "• Suriluvchan eshiklar\n"
        "• Maxsus buyurtma asosida\n\n"
        "Bizni tanlaganingiz uchun rahmat! 🙏",
        reply_markup=get_main_menu_keyboard(message.from_user.id),
        parse_mode="HTML"
    )

# ============== SEARCH FUNCTIONALITY ==============

@dp.message(F.text == "🔍 Qidirish")
async def start_search(message: Message, state: FSMContext):
    """Start search"""
    await state.clear()
    await message.answer(
        "🔍 <b>Mahsulot Qidirish</b>\n\n"
        "Iltimos, qidirayotgan mahsulot nomini yoki kalit so'zni kiriting:",
        reply_markup=get_cancel_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(SearchState.query)

@dp.message(SearchState.query, F.text == "❌ Bekor qilish")
async def cancel_search(message: Message, state: FSMContext):
    """Cancel search"""
    await state.clear()
    await message.answer(
        "❌ Qidiruv bekor qilindi.",
        reply_markup=get_main_menu_keyboard(message.from_user.id)
    )

@dp.message(SearchState.query)
async def process_search(message: Message, state: FSMContext):
    """Process search query"""
    query = message.text.strip()
    
    if len(query) < 2:
        await message.answer("❌ Iltimos, kamida 2 ta belgi kiriting.")
        return
    
    products = db.search_products(query)
    
    if not products:
        await message.answer(
            f"❌ <b>'{query}'</b> bo'yicha mahsulotlar topilmadi.\n\n"
            "Boshqa kalit so'z bilan qayta urinib ko'ring.",
            reply_markup=get_main_menu_keyboard(message.from_user.id),
            parse_mode="HTML"
        )
        await state.clear()
        return
    
    # Show first product from search results
    await show_product_carousel(message, category="ALL", index=0, user_id=message.from_user.id)
    await state.clear()

# ============== FAVORITES FUNCTIONALITY ==============

async def show_favorites_carousel(message: Message, index: int = 0, user_id: Optional[int] = None, edit: bool = False):
    """Show favorites in carousel view"""
    try:
        favorites = db.get_favorites(user_id or message.from_user.id)
        
        if not favorites:
            text = "❤️ <b>Sevimlilar</b>\n\nHozircha sevimlilar ro'yxati bo'sh.\nMahsulotlarni ko'rib chiqib, ❤️ tugmasini bosing."
            if edit:
                await message.edit_text(text, parse_mode="HTML", reply_markup=get_main_menu_keyboard(user_id or message.from_user.id))
            else:
                await message.answer(text, parse_mode="HTML", reply_markup=get_main_menu_keyboard(user_id or message.from_user.id))
            return
        
        total_products = len(favorites)
        if total_products == 0:
            text = "❤️ <b>Sevimlilar</b>\n\nHozircha sevimlilar ro'yxati bo'sh."
            if edit:
                await message.edit_text(text, parse_mode="HTML", reply_markup=get_main_menu_keyboard(user_id or message.from_user.id))
            else:
                await message.answer(text, parse_mode="HTML", reply_markup=get_main_menu_keyboard(user_id or message.from_user.id))
            return
        
        index = index % total_products
        product = favorites[index]
        
        if not product:
            logger.error(f"Favorite product at index {index} is None")
            if not edit:
                await message.answer(
                    "❌ Xatolik yuz berdi. Iltimos, keyinroq urinib ko'ring.",
                    reply_markup=get_main_menu_keyboard(user_id or message.from_user.id),
                    parse_mode="HTML"
                )
            return
        
        try:
            info = format_product_info(product)
            caption = f"❤️ <b>Sevimlilar</b> ({index + 1}/{total_products})\n\n{info}"
            keyboard = get_favorites_carousel_keyboard(index, total_products, product['id'])
        except Exception as e:
            logger.error(f"Error formatting favorite product info: {e}", exc_info=True)
            info = f"🔷 <b>{product.get('name', 'N/A')}</b>\n\n💰 Narxi: {format_price(product.get('price', 0), product.get('currency', 'USD'))}"
            caption = f"❤️ <b>Sevimlilar</b> ({index + 1}/{total_products})\n\n{info}"
            keyboard = get_favorites_carousel_keyboard(index, total_products, product['id'])
        
        try:
            if edit:
                from aiogram.types import InputMediaPhoto, InputMediaVideo
                
                media = None
                if product.get('media_file_id'):
                    if product['media_type'] == 'video':
                        media = InputMediaVideo(media=product['media_file_id'], caption=caption, parse_mode="HTML")
                    else:
                        media = InputMediaPhoto(media=product['media_file_id'], caption=caption, parse_mode="HTML")
                
                if media:
                    await message.edit_media(media=media, reply_markup=keyboard)
                else:
                    await message.edit_text(caption, reply_markup=keyboard, parse_mode="HTML")
            else:
                if product.get('media_file_id'):
                    if product['media_type'] == 'video':
                        await message.answer_video(product['media_file_id'], caption=caption, parse_mode="HTML", reply_markup=keyboard)
                    else:
                        await message.answer_photo(product['media_file_id'], caption=caption, parse_mode="HTML", reply_markup=keyboard)
                else:
                    await message.answer(caption, reply_markup=keyboard, parse_mode="HTML")
        except Exception as e:
            logger.error(f"Error showing favorite carousel: {e}", exc_info=True)
            if not edit:
                await message.answer(
                    "❌ Xatolik yuz berdi. Iltimos, keyinroq urinib ko'ring.",
                    reply_markup=get_main_menu_keyboard(user_id or message.from_user.id),
                    parse_mode="HTML"
                )
    except Exception as e:
        logger.error(f"Error in show_favorites_carousel: {e}", exc_info=True)
        if not edit:
            await message.answer(
                "❌ Xatolik yuz berdi. Iltimos, keyinroq urinib ko'ring.",
                reply_markup=get_main_menu_keyboard(user_id or message.from_user.id),
                parse_mode="HTML"
            )

@dp.message(F.text == "❤️ Sevimlilar")
async def show_favorites(message: Message):
    """Show user's favorite products"""
    await show_favorites_carousel(message, index=0, user_id=message.from_user.id)

@dp.callback_query(F.data.startswith("car_fav:"))
async def favorites_carousel_navigate_callback(callback: CallbackQuery):
    """Handle favorites carousel navigation"""
    _, index = callback.data.split(":")
    await show_favorites_carousel(callback.message, int(index), user_id=callback.from_user.id, edit=True)
    await callback.answer()

@dp.callback_query(F.data.startswith("favorite:"))
async def toggle_favorite(callback: CallbackQuery):
    """Toggle favorite status"""
    product_id = int(callback.data.split(":")[1])
    user_id = callback.from_user.id
    
    is_favorite = db.is_favorite(user_id, product_id)
    
    # Check if we're in favorites carousel (check callback message caption)
    is_in_favorites = False
    try:
        if hasattr(callback.message, 'caption') and callback.message.caption:
            if "❤️ Sevimlilar" in callback.message.caption:
                is_in_favorites = True
    except:
        pass
    
    if is_favorite:
        db.remove_favorite(user_id, product_id)
        await callback.answer("❌ Sevimlilardan olib tashlandi!")
        
        # If in favorites carousel, refresh it
        if is_in_favorites:
            await show_favorites_carousel(callback.message, index=0, user_id=user_id, edit=True)
            return
    else:
        db.add_favorite(user_id, product_id)
        await callback.answer("❤️ Sevimlilariga qo'shildi!")
    
    # Update the message with new favorite status
    product = db.get_product(product_id)
    if product:
        is_fav = db.is_favorite(user_id, product_id)
        
        # Check if we're in favorites carousel
        if is_in_favorites:
            # Find current index in favorites
            favorites = db.get_favorites(user_id)
            try:
                current_index = next(i for i, p in enumerate(favorites) if p['id'] == product_id)
                await show_favorites_carousel(callback.message, index=current_index, user_id=user_id, edit=True)
            except:
                # If product not found in favorites, show first favorite
                await show_favorites_carousel(callback.message, index=0, user_id=user_id, edit=True)
        else:
            # Regular product view update
            info = format_product_info(product)
            keyboard = get_product_inline_keyboard(product_id, is_admin=user_id in ADMIN_IDS, is_favorite=is_fav)
            
            try:
                if product.get('media_file_id'):
                    from aiogram.types import InputMediaPhoto, InputMediaVideo
                    if product['media_type'] == 'video':
                        media = InputMediaVideo(media=product['media_file_id'], caption=info, parse_mode="HTML")
                    else:
                        media = InputMediaPhoto(media=product['media_file_id'], caption=info, parse_mode="HTML")
                    await callback.message.edit_media(media=media, reply_markup=keyboard)
                else:
                    await callback.message.edit_text(info, reply_markup=keyboard, parse_mode="HTML")
            except Exception as e:
                logger.error(f"Failed to update favorite: {e}")

# ============== USER ORDERS HISTORY ==============

@dp.message(F.text == "📋 Mening Buyurtmalarim")
async def show_user_orders(message: Message):
    """Show user's order history"""
    orders = db.get_user_orders(message.from_user.id)
    
    if not orders:
        await message.answer(
            "📋 <b>Mening Buyurtmalarim</b>\n\n"
            "Hozircha buyurtmalar yo'q.\n"
            "Mahsulotlarni ko'rib chiqib, buyurtma bering!",
            reply_markup=get_main_menu_keyboard(message.from_user.id),
            parse_mode="HTML"
        )
        return
    
    text = "📋 <b>Mening Buyurtmalarim</b>\n\n"
    
    for order in orders[:10]:  # Show last 10 orders
        status_emoji = {
            'pending': '⏳',
            'accepted': '✅',
            'rejected': '❌'
        }
        status_text = {
            'pending': 'Kutilmoqda',
            'accepted': 'Qabul qilindi',
            'rejected': 'Rad etilgan'
        }
        
        emoji = status_emoji.get(order['status'], '📦')
        status = status_text.get(order['status'], order['status'])
        
        text += f"{emoji} <b>Buyurtma #{order['id']}</b>\n"
        text += f"Mahsulot: {order.get('product_name', 'N/A')}\n"
        text += f"Holat: {status}\n"
        text += f"Vaqt: {order.get('created_at', 'N/A')}\n\n"
    
    if len(orders) > 10:
        text += f"... va yana {len(orders) - 10} ta buyurtma"
    
    await message.answer(text, reply_markup=get_main_menu_keyboard(message.from_user.id), parse_mode="HTML")

# =============================================================================
# PRODUCT VIEWING HANDLERS
# =============================================================================

@dp.callback_query(F.data.startswith("order:"))
async def order_product_callback(callback: CallbackQuery, state: FSMContext):
    """Handle order product button"""
    product_id = int(callback.data.split(":")[1])
    product = db.get_product(product_id)
    
    if not product:
        await callback.answer("Mahsulot topilmadi!", show_alert=True)
        return
    
    await state.update_data(
        product_id=product_id,
        product_name=product['name']
    )
    
    await callback.message.answer(
        f"🛒 <b>Buyurtma Berish: {product['name']}</b>\n\n"
        f"👤 Iltimos, <b>To'liq Ismingizni</b> kiriting:",
        reply_markup=get_cancel_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(OrderState.full_name)
    await callback.answer()

# =============================================================================
# ADMIN HANDLERS
# =============================================================================

@dp.message(F.text == "🔐 Admin Paneli")
async def admin_panel(message: Message, state: FSMContext):
    """Admin panel access"""
    await state.clear()
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("❌ Kirish taqiqlangan!")
        return
    
    await message.answer(
        "🔐 <b>Admin Paneli</b>\n\n"
        "Xush kelibsiz, Admin! Harakatni tanlang:",
        reply_markup=get_admin_keyboard(),
        parse_mode="HTML"
    )

@dp.message(F.text == "🏠 Bosh Menyuga Qaytish")
async def back_to_main(message: Message, state: FSMContext):
    """Back to main menu"""
    await state.clear()
    await message.answer(
        "🏠 Bosh Menyu",
        reply_markup=get_main_menu_keyboard(message.from_user.id)
    )

# ============== ADD PRODUCT ==============

@dp.message(F.text == "➕ Mahsulot Qo'shish")
async def add_product_start(message: Message, state: FSMContext):
    """Start add product flow"""
    if message.from_user.id not in ADMIN_IDS:
        return
    
    await state.clear()
    categories = db.get_categories()
    
    if not categories:
        await message.answer(
            "⚠️ Hozircha kategoriyalar yo'q. Iltimos, avval <b>➕ Kategoriya Qo'shish</b> tugmasi orqali kategoriya yarating.",
            reply_markup=get_admin_keyboard(),
            parse_mode="HTML"
        )
        return

    buttons = []
    for cat in categories:
        buttons.append([InlineKeyboardButton(text=cat, callback_data=f"add_prod_cat:{cat}")])
    keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    
    await message.answer(
        "➕ <b>Yangi Mahsulot Qo'shish</b>\n\n"
        "📂 Iltimos, mahsulot uchun <b>Kategoriyani</b> tanlang:",
        reply_markup=keyboard,
        parse_mode="HTML"
    )
    await state.set_state(AddProductState.category)

@dp.callback_query(AddProductState.category, F.data.startswith("add_prod_cat:"))
async def add_product_category_select(callback: CallbackQuery, state: FSMContext):
    """Select category"""
    category = callback.data.split(":", 1)[1]
    await state.update_data(category=category)
    
    await callback.message.edit_text(
        f"📂 Kategoriya tanlandi: <b>{category}</b>\n\n"
        "🖼️ Iltimos, mahsulotning <b>Rasmini</b> yoki <b>Videosini</b> yuklang:",
        parse_mode="HTML"
    )
    await state.set_state(AddProductState.media)
    await callback.answer()

@dp.message(AddProductState.media, F.text == "❌ Bekor qilish")
async def add_product_cancel(message: Message, state: FSMContext):
    """Cancel add product"""
    await state.clear()
    await message.answer(
        "❌ Mahsulot qo'shish bekor qilindi.",
        reply_markup=get_admin_keyboard()
    )

@dp.message(AddProductState.media)
async def add_product_media(message: Message, state: FSMContext):
    """Get product media"""
    if message.photo:
        file_id = message.photo[-1].file_id
        media_type = 'photo'
    elif message.video:
        file_id = message.video.file_id
        media_type = 'video'
    else:
        await message.answer("❌ Iltimos, rasm yoki video yuklang.")
        return
    
    await state.update_data(media_file_id=file_id, media_type=media_type)
    await message.answer(
        "📝 Mahsulot <b>Nomini</b> kiriting:",
        reply_markup=get_cancel_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(AddProductState.name)

@dp.message(AddProductState.name, F.text == "❌ Bekor qilish")
async def add_product_name_cancel(message: Message, state: FSMContext):
    """Cancel add product"""
    await add_product_cancel(message, state)

@dp.message(AddProductState.name)
async def add_product_name(message: Message, state: FSMContext):
    """Get product name and ask for currency"""
    await state.update_data(name=message.text)
    await message.answer(
        "💵 Iltimos, mahsulot <b>Valyutasini</b> tanlang:",
        reply_markup=get_currency_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(AddProductState.currency)

@dp.message(AddProductState.currency, F.text == "❌ Bekor qilish")
async def add_product_currency_cancel(message: Message, state: FSMContext):
    """Cancel add product"""
    await add_product_cancel(message, state)

@dp.message(AddProductState.currency)
async def add_product_currency(message: Message, state: FSMContext):
    """Get currency"""
    currency_code = "USD"
    if "UZS" in message.text:
        currency_code = "UZS"
    elif "USD" in message.text:
        currency_code = "USD"
    else:
        # Default to USD if something else is sent, or strictly enforce? 
        # Let's be strict to avoid errors.
        if message.text not in ["💵 USD ($)", "🇺🇿 UZS (so'm)"]:
             await message.answer("⚠️ Iltimos, quyidagi tugmalardan birini tanlang:", reply_markup=get_currency_keyboard())
             return

    await state.update_data(currency=currency_code)
    
    example = "100" if currency_code == "USD" else "120000"
    
    await message.answer(
        f"💰 Iltimos, mahsulot <b>Narxini</b> kiriting:\n\n"
        f"M-n: <b>{example}</b> (faqat raqamlar)",
        reply_markup=get_cancel_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(AddProductState.price)

@dp.message(AddProductState.price, F.text == "❌ Bekor qilish")
async def add_product_price_cancel(message: Message, state: FSMContext):
    """Cancel add product"""
    await add_product_cancel(message, state)

@dp.message(AddProductState.price)
async def add_product_price(message: Message, state: FSMContext):
    """Get product price"""
    try:
        # Remove spaces if user entered "100 000"
        price_text = message.text.replace(' ', '').replace(',', '.')
        price = float(price_text)
        if price <= 0:
            raise ValueError
    except ValueError:
        await message.answer("❌ Iltimos, to'g'ri narx kiriting (faqat raqamlar).")
        return
    
    await state.update_data(price=price)
    await message.answer(
        "📄 Mahsulot <b>Tavsifini</b> kiriting:\n"
        "(yoki o'tkazib yuborish uchun tugmani bosing)",
        reply_markup=get_skip_cancel_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(AddProductState.description)

@dp.message(AddProductState.description, F.text == "❌ Bekor qilish")
async def add_product_desc_cancel(message: Message, state: FSMContext):
    """Cancel add product"""
    await add_product_cancel(message, state)

@dp.message(AddProductState.description, F.text == "⏭️ O'tkazib yuborish")
async def add_product_desc_skip(message: Message, state: FSMContext):
    """Skip description"""
    await state.update_data(description="", material="", sizes="")
    await add_product_show_confirm(message, state)

@dp.message(AddProductState.description)
async def add_product_description(message: Message, state: FSMContext):
    """Get product description"""
    await state.update_data(description=message.text, material="", sizes="")
    await add_product_show_confirm(message, state)

async def add_product_show_confirm(message: Message, state: FSMContext):
    """Show confirmation"""
    data = await state.get_data()
    
    media_type_str = "Rasm" if data['media_type'] == 'photo' else "Video"
    info = format_product_info(data)
    
    await message.answer(
        f"✅ <b>Mahsulotni tasdiqlaysizmi?</b>\n\n"
        f"{info}",
        reply_markup=get_confirmation_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(AddProductState.confirm)

@dp.message(AddProductState.confirm, F.text == "❌ Bekor qilish")
async def add_product_confirm_cancel(message: Message, state: FSMContext):
    """Cancel add product"""
    await add_product_cancel(message, state)

@dp.message(AddProductState.confirm, F.text == "✅ Ha")
async def add_product_confirm_yes(message: Message, state: FSMContext):
    """Save product"""
    data = await state.get_data()
    
    # Validate required fields
    required_fields = ['name', 'price', 'category', 'media_file_id', 'media_type']
    missing_fields = [field for field in required_fields if not data.get(field)]
    
    if missing_fields:
        await message.answer(
            f"❌ <b>Xatolik:</b> Quyidagi maydonlar to'ldirilmagan:\n"
            f"• {', '.join(missing_fields)}\n\n"
            f"Iltimos, qaytadan urinib ko'ring.",
            reply_markup=get_admin_keyboard(),
            parse_mode="HTML"
        )
        await state.clear()
        return
    
    # Ensure optional fields have default values
    if 'description' not in data:
        data['description'] = ''
    if 'material' not in data:
        data['material'] = ''
    if 'sizes' not in data:
        data['sizes'] = ''
    if 'currency' not in data:
        data['currency'] = 'USD'
    
    try:
        product_id = db.add_product(data)
        await message.answer(
            f"✅ <b>Mahsulot Muvaffaqiyatli Qo'shildi!</b>\n\n"
            f"🆔 Mahsulot ID: <code>#{product_id}</code>\n"
            f"📝 Nomi: <b>{data['name']}</b>\n"
            f"💰 Narxi: {format_price(data['price'], data.get('currency', 'USD'))}\n"
            f"📁 Kategoriya: <b>{data['category']}</b>",
            reply_markup=get_admin_keyboard(),
            parse_mode="HTML"
        )
    except Exception as e:
        logger.error(f"Failed to add product: {e}", exc_info=True)
        await message.answer(
            f"❌ <b>Mahsulot qo'shishda xatolik yuz berdi.</b>\n\n"
            f"Xatolik tafsilotlari: <code>{str(e)}</code>\n\n"
            f"Iltimos, qaytadan urinib ko'ring yoki administratorga murojaat qiling.",
            reply_markup=get_admin_keyboard(),
            parse_mode="HTML"
        )
    
    await state.clear()

@dp.message(AddProductState.confirm, F.text == "❌ Yo'q")
async def add_product_confirm_no(message: Message, state: FSMContext):
    """Don't save product"""
    await message.answer(
        "❌ Mahsulot saqlanmadi.",
        reply_markup=get_admin_keyboard()
    )
    await state.clear()

# ============== ADD CATEGORY ==============



@dp.message(F.text == "🗂 Kategoriyalarni Boshqarish")
async def show_category_management(message: Message, state: FSMContext):
    """Show category management menu"""
    if message.from_user.id not in ADMIN_IDS:
        return
    await state.clear()
    await message.answer(
        "🗂 <b>Kategoriyalarni Boshqarish</b>",
        reply_markup=get_category_management_keyboard(),
        parse_mode="HTML"
    )

@dp.message(F.text == "➕ Kategoriya Qo'shish")
async def start_add_category(message: Message, state: FSMContext):
    """Start add category"""
    if message.from_user.id not in ADMIN_IDS:
        return
    
    await message.answer(
        "📝 Yangi kategoriya nomini kiriting:",
        reply_markup=get_cancel_keyboard()
    )
    await state.set_state(AddCategoryState.name)

@dp.message(F.text == "⬅️ Orqaga")
async def back_to_admin_menu(message: Message, state: FSMContext):
    """Back to admin menu"""
    if message.from_user.id not in ADMIN_IDS:
        return
    await state.clear()
    await message.answer("🔐 Admin Paneli", reply_markup=get_admin_keyboard())

# --- RENAME CATEGORY ---
@dp.message(F.text == "✏️ Nomini O'zgartirish")
async def start_rename_category(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return
    
    categories = db.get_categories()
    if not categories:
        await message.answer("⚠️ Kategoriyalar mavjud emas.")
        return

    buttons = [[KeyboardButton(text=c)] for c in categories]
    buttons.append([KeyboardButton(text="❌ Bekor qilish")])
    
    keyboard = ReplyKeyboardMarkup(keyboard=buttons, resize_keyboard=True)
    
    await message.answer("Qaysi kategoriyani nomini o'zgartirmoqchisiz?", reply_markup=keyboard)
    await state.set_state(ManageCategoryState.rename_select)

@dp.message(ManageCategoryState.rename_select)
async def process_rename_category_selection(message: Message, state: FSMContext):
    if message.text == "❌ Bekor qilish":
        await show_category_management(message, state)
        return
        
    category_name = message.text
    # Verify category exists
    categories = db.get_categories()
    if category_name not in categories:
        await message.answer("❌ Bunday kategoriya topilmadi.")
        return
        
    await state.update_data(old_name=category_name)
    await message.answer(
        f"📝 <b>{category_name}</b> uchun yangi nom kiriting:",
        reply_markup=get_cancel_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(ManageCategoryState.rename_input)

@dp.message(ManageCategoryState.rename_input)
async def process_rename_category_input(message: Message, state: FSMContext):
    if message.text == "❌ Bekor qilish":
        await show_category_management(message, state)
        return

    data = await state.get_data()
    old_name = data['old_name']
    new_name = message.text
    
    if db.update_category(old_name, new_name):
        await message.answer(f"✅ Kategoriya nomi <b>{new_name}</b> ga o'zgartirildi!", parse_mode="HTML", reply_markup=get_category_management_keyboard())
    else:
        await message.answer("❌ Xatolik: Bunday nomli kategoriya allaqachon mavjud bo'lishi mumkin.")
        
    await state.clear()

# --- DELETE CATEGORY ---
@dp.message(F.text == "❌ Kategoriyani O'chirish")
async def start_delete_category(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return
    
    categories = db.get_categories()
    if not categories:
        await message.answer("⚠️ Kategoriyalar mavjud emas.")
        return

    buttons = [[KeyboardButton(text=c)] for c in categories]
    buttons.append([KeyboardButton(text="❌ Bekor qilish")])
    
    keyboard = ReplyKeyboardMarkup(keyboard=buttons, resize_keyboard=True)
    
    await message.answer("Qaysi kategoriyani o'chirmoqchisiz?\n⚠️ Bu kategoriya ichidagi mahsulotlar 'Uncategorized' ga o'tkaziladi.", reply_markup=keyboard)
    await state.set_state(ManageCategoryState.delete_select)

@dp.message(ManageCategoryState.delete_select)
async def process_delete_category(message: Message, state: FSMContext):
    if message.text == "❌ Bekor qilish":
        await show_category_management(message, state)
        return
        
    category_name = message.text
    if db.delete_category(category_name):
        await message.answer(f"✅ <b>{category_name}</b> kategoriyasi o'chirildi.", parse_mode="HTML", reply_markup=get_category_management_keyboard())
    else:
        await message.answer("❌ Xatolik yuz berdi.")
        
    await state.clear()

@dp.message(AddCategoryState.name)
async def add_category_name(message: Message, state: FSMContext):
    """Add category name"""
    if message.text == "❌ Bekor qilish":
        await show_category_management(message, state)
        return
        
    name = message.text
    if db.add_category(name):
        await message.answer(f"✅ <b>{name}</b> kategoriyasi qo'shildi!", parse_mode="HTML", reply_markup=get_category_management_keyboard())
    else:
        await message.answer("❌ Bunday kategoriya allaqachon mavjud!", reply_markup=get_category_management_keyboard())
    
    await state.clear()

# ============== BROADCAST SYSTEM ==============

@dp.message(F.text == "📢 Reklama Yuborish")
async def start_broadcast(message: Message, state: FSMContext):
    """Start broadcast flow"""
    if message.from_user.id not in ADMIN_IDS:
        return
    
    await message.answer(
        "📢 <b>Reklama Yuborish</b>\n\n"
        "Xabarni yuboring (Matn, Rasm yoki Video).\n"
        "Barcha foydalanuvchilarga yuboriladi.",
        reply_markup=get_cancel_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(BroadcastState.message)

@dp.message(BroadcastState.message, F.text == "❌ Bekor qilish")
async def cancel_broadcast(message: Message, state: FSMContext):
    """Cancel broadcast"""
    await state.clear()
    await message.answer("❌ Reklama yuborish bekor qilindi.", reply_markup=get_admin_keyboard())

@dp.message(BroadcastState.message)
async def process_broadcast_message(message: Message, state: FSMContext):
    """Process broadcast message"""
    # Save message ID and chat ID to copy it later
    await state.update_data(message_id=message.message_id, chat_id=message.chat.id)
    
    await message.answer(
        "✅ <b>Xabarni tasdiqlaysizmi?</b>\n\n"
        "Bu xabar barcha foydalanuvchilarga yuboriladi.",
        reply_markup=get_confirmation_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(BroadcastState.confirm)

@dp.message(BroadcastState.confirm, F.text == "✅ Ha")
async def confirm_broadcast(message: Message, state: FSMContext):
    """Send broadcast"""
    data = await state.get_data()
    message_id = data['message_id']
    chat_id = data['chat_id']
    
    users = db.get_all_users()
    count = 0
    blocked = 0
    
    status_msg = await message.answer(f"⏳ Yuborilmoqda... (0/{len(users)})", reply_markup=ReplyKeyboardRemove())
    
    for user in users:
        try:
            await bot.copy_message(
                chat_id=user['user_id'],
                from_chat_id=chat_id,
                message_id=message_id
            )
            count += 1
        except Exception as e:
            logger.error(f"Failed to send to {user['user_id']}: {e}")
            blocked += 1
            
        if count % 10 == 0:
            try:
                await status_msg.edit_text(f"⏳ Yuborilmoqda... ({count}/{len(users)})")
            except:
                pass
            await asyncio.sleep(0.05) # Avoid hitting limits
            
    await status_msg.delete()
    await message.answer(
        f"✅ <b>Reklama yuborildi!</b>\n\n"
        f"👥 Jami: {len(users)}\n"
        f"✅ Yuborildi: {count}\n"
        f"🚫 Bloklagan/Xatolik: {blocked}",
        reply_markup=get_admin_keyboard(),
        parse_mode="HTML"
    )
    await state.clear()

@dp.message(BroadcastState.confirm)
async def cancel_broadcast_confirm(message: Message, state: FSMContext):
    """Cancel broadcast"""
    await state.clear()
    await message.answer("❌ Reklama yuborish bekor qilindi.", reply_markup=get_admin_keyboard())
    
    await state.clear()

# ============== DELETE PRODUCT ==============

@dp.message(F.text == "❌ Mahsulotni O'chirish")
async def delete_product_start(message: Message, state: FSMContext):
    """Start delete product flow"""
    if message.from_user.id not in ADMIN_IDS:
        return
    
    await state.clear()
    products = db.get_all_products(limit=20)
    
    if not products:
        await message.answer("📭 O'chirish uchun mahsulotlar yo'q.", reply_markup=get_admin_keyboard())
        return
    
    text = "❌ <b>O'chirish uchun mahsulotni tanlang:</b>\n\n"
    for p in products:
        text += f"🆔 <code>#{p['id']}</code> - <b>{p['name']}</b>\n"
    
    text += "\nO'chirish uchun Mahsulot ID sini kiriting:"
    
    await message.answer(text, reply_markup=get_cancel_keyboard(), parse_mode="HTML")
    await state.set_state(DeleteProductState.select_product)

@dp.message(DeleteProductState.select_product, F.text == "❌ Bekor qilish")
async def delete_product_cancel(message: Message, state: FSMContext):
    """Cancel delete product"""
    await state.clear()
    await message.answer("❌ O'chirish bekor qilindi.", reply_markup=get_admin_keyboard())

@dp.message(DeleteProductState.select_product)
async def delete_product_select(message: Message, state: FSMContext):
    """Select product to delete"""
    try:
        product_id = int(message.text.replace('#', '').strip())
    except ValueError:
        await message.answer("❌ Iltimos, to'g'ri Mahsulot ID sini kiriting (raqam).")
        return
    
    product = db.get_product(product_id)
    if not product:
        await message.answer("❌ Mahsulot topilmadi. Qaytadan urinib ko'ring.")
        return
    
    await state.update_data(product_id=product_id, product_name=product['name'])
    
    await message.answer(
        f"⚠️ <b>Haqiqatan ham o'chirmoqchimisiz?</b>\n\n"
        f"🆔 <code>#{product_id}</code>\n"
        f"📝 <b>{product['name']}</b>\n\n"
        f"Bu amalni ortga qaytarib bo'lmaydi!",
        reply_markup=get_confirmation_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(DeleteProductState.confirm)

@dp.message(DeleteProductState.confirm, F.text == "❌ Bekor qilish")
async def delete_product_confirm_cancel(message: Message, state: FSMContext):
    """Cancel delete"""
    await delete_product_cancel(message, state)

@dp.message(DeleteProductState.confirm, F.text == "✅ Ha")
async def delete_product_confirm_yes(message: Message, state: FSMContext):
    """Confirm delete"""
    data = await state.get_data()
    product_id = data['product_id']
    
    try:
        if db.delete_product(product_id):
            await message.answer(
                f"✅ <b>Mahsulot #{product_id} muvaffaqiyatli o'chirildi!</b>",
                reply_markup=get_admin_keyboard(),
                parse_mode="HTML"
            )
        else:
            await message.answer(
                "❌ Mahsulotni o'chirish amalga oshmadi.",
                reply_markup=get_admin_keyboard()
            )
    except Exception as e:
        logger.error(f"Failed to delete product: {e}")
        await message.answer(
            "❌ O'chirishda xatolik yuz berdi.",
            reply_markup=get_admin_keyboard()
        )
    
    await state.clear()

@dp.message(DeleteProductState.confirm, F.text == "❌ Yo'q")
async def delete_product_confirm_no(message: Message, state: FSMContext):
    """Don't delete"""
    await message.answer(
        "❌ O'chirish bekor qilindi.",
        reply_markup=get_admin_keyboard()
    )
    await state.clear()

# ============== EDIT PRODUCT ==============

@dp.message(F.text == "✏️ Mahsulotni Tahrirlash")
async def edit_product_start(message: Message, state: FSMContext):
    """Start edit product flow"""
    if message.from_user.id not in ADMIN_IDS:
        return
    
    await state.clear()
    products = db.get_all_products(limit=20)
    
    if not products:
        await message.answer("📭 Tahrirlash uchun mahsulotlar yo'q.", reply_markup=get_admin_keyboard())
        return
    
    text = "✏️ <b>Tahrirlash uchun mahsulotni tanlang:</b>\n\n"
    for p in products:
        text += f"🆔 <code>#{p['id']}</code> - <b>{p['name']}</b>\n"
    
    text += "\nTahrirlash uchun Mahsulot ID sini kiriting:"
    
    await message.answer(text, reply_markup=get_cancel_keyboard(), parse_mode="HTML")
    await state.set_state(EditProductState.select_product)

@dp.message(EditProductState.select_product, F.text == "❌ Bekor qilish")
async def edit_product_cancel(message: Message, state: FSMContext):
    """Cancel edit product"""
    await state.clear()
    await message.answer("❌ Tahrirlash bekor qilindi.", reply_markup=get_admin_keyboard())

@dp.message(EditProductState.select_product)
async def edit_product_select(message: Message, state: FSMContext):
    """Select product to edit"""
    try:
        product_id = int(message.text.replace('#', '').strip())
    except ValueError:
        await message.answer("❌ Iltimos, to'g'ri Mahsulot ID sini kiriting (raqam).")
        return
    
    product = db.get_product(product_id)
    if not product:
        await message.answer("❌ Mahsulot topilmadi. Qaytadan urinib ko'ring.")
        return
    
    await state.update_data(product_id=product_id)
    
    # Show product info
    info = format_product_info(product)
    
    # Send media if exists
    if product.get('media_file_id'):
        try:
            if product['media_type'] == 'video':
                await message.answer_video(product['media_file_id'])
            else:
                await message.answer_photo(product['media_file_id'])
        except Exception as e:
            logger.error(f"Failed to send media: {e}")
    
    await message.answer(
        info + "\n\n✏️ <b>Tahrirlash uchun maydonni tanlang:</b>",
        reply_markup=get_edit_fields_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(EditProductState.select_field)

@dp.message(EditProductState.select_field, F.text == "❌ Bekor qilish")
async def edit_field_cancel(message: Message, state: FSMContext):
    """Cancel edit"""
    await edit_product_cancel(message, state)

@dp.message(EditProductState.select_field, F.text == "◀️ Orqaga")
async def edit_field_back(message: Message, state: FSMContext):
    """Go back to product selection"""
    await edit_product_start(message, state)

@dp.message(EditProductState.select_field)
async def edit_product_field(message: Message, state: FSMContext):
    """Select field to edit"""
    field_map = {
        "📝 Nomi": "name",
        "💰 Narxi": "price",
        "📄 Tavsif": "description",
        "🖼️ Media": "media",
        "🔧 Material": "material",
        "📏 O'lchamlari": "sizes",
        "📁 Kategoriya": "category",
        "💵 Valyuta": "currency"
    }
    
    field = field_map.get(message.text)
    if not field:
        await message.answer("❌ Iltimos, klaviaturadan to'g'ri maydonni tanlang.")
        return
    
    await state.update_data(edit_field=field)
    
    if field == "media":
        await message.answer(
            "🖼️ Yangi <b>Rasm</b> yoki <b>Video</b> yuklang:",
            reply_markup=get_cancel_keyboard(),
            parse_mode="HTML"
        )
    elif field == "currency":
        await message.answer(
            "💵 Iltimos, mahsulot <b>Valyutasini</b> tanlang:",
            reply_markup=get_currency_keyboard(),
            parse_mode="HTML"
        )
    else:
        field_prompts = {
            "name": "📝 Yangi <b>Nomni</b> kiriting:",
            "price": "💰 Yangi <b>Narxni</b> kiriting:",
            "description": "📄 Yangi <b>Tavsifni</b> kiriting:",
            "material": "🔧 Yangi <b>Materialni</b> kiriting:",
            "sizes": "📏 Yangi <b>O'lchamlarni</b> kiriting:",
            "category": "📁 Yangi <b>Kategoriyani</b> kiriting:"
        }
        await message.answer(
            field_prompts[field],
            reply_markup=get_cancel_keyboard(),
            parse_mode="HTML"
        )
    
    await state.set_state(EditProductState.new_value)

@dp.message(EditProductState.new_value, F.text == "❌ Bekor qilish")
async def edit_new_value_cancel(message: Message, state: FSMContext):
    """Cancel edit"""
    await edit_product_cancel(message, state)

@dp.message(EditProductState.new_value)
async def edit_product_new_value(message: Message, state: FSMContext):
    """Get new value"""
    data = await state.get_data()
    field = data['edit_field']
    
    if field == "media":
        if message.photo:
            new_value = message.photo[-1].file_id
            media_type = 'photo'
        elif message.video:
            new_value = message.video.file_id
            media_type = 'video'
        else:
            await message.answer("❌ Iltimos, rasm yoki video yuklang.")
            return
        
        updates = {'media_file_id': new_value, 'media_type': media_type}
        display_value = "Rasm" if media_type == 'photo' else "Video"
    elif field == "currency":
        currency_code = "USD"
        if "UZS" in message.text:
            currency_code = "UZS"
        elif "USD" in message.text:
            currency_code = "USD"
        else:
            if message.text not in ["💵 USD ($)", "🇺🇿 UZS (so'm)"]:
                await message.answer("⚠️ Iltimos, quyidagi tugmalardan birini tanlang:", reply_markup=get_currency_keyboard())
                return
        
        new_value = currency_code
        updates = {field: new_value}
        currency_symbol = '$' if currency_code == 'USD' else 'so\'m'
        display_value = f"{currency_code} ({currency_symbol})"
    else:
        new_value = message.text
        
        if field == "price":
            try:
                new_value = float(new_value.replace(',', '.').replace(' ', ''))
                if new_value <= 0:
                    raise ValueError
            except ValueError:
                await message.answer("❌ Iltimos, to'g'ri narx kiriting.")
                return
        
        updates = {field: new_value}
        display_value = new_value
    
    await state.update_data(updates=updates)
    
    field_names = {
        "name": "Nomi",
        "price": "Narxi",
        "description": "Tavsifi",
        "material": "Materiali",
        "sizes": "O'lchamlari",
        "category": "Kategoriyasi",
        "currency": "Valyutasi"
    }
    field_display = field_names.get(field, field.capitalize())
    
    await message.answer(
        f"⚠️ <b>Yangilanishni tasdiqlaysizmi?</b>\n\n"
        f"Maydon: <b>{field_display}</b>\n"
        f"Yangi qiymat: <b>{display_value}</b>",
        reply_markup=get_confirmation_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(EditProductState.confirm)

@dp.message(EditProductState.confirm, F.text == "❌ Bekor qilish")
async def edit_confirm_cancel(message: Message, state: FSMContext):
    """Cancel edit"""
    await edit_product_cancel(message, state)

@dp.message(EditProductState.confirm, F.text == "✅ Ha")
async def edit_confirm_yes(message: Message, state: FSMContext):
    """Confirm edit"""
    data = await state.get_data()
    product_id = data['product_id']
    updates = data['updates']
    
    try:
        if db.update_product(product_id, updates):
            await message.answer(
                f"✅ <b>Mahsulot #{product_id} muvaffaqiyatli yangilandi!</b>",
                reply_markup=get_admin_keyboard(),
                parse_mode="HTML"
            )
        else:
            await message.answer(
                "❌ Mahsulotni yangilash amalga oshmadi.",
                reply_markup=get_admin_keyboard()
            )
    except Exception as e:
        logger.error(f"Failed to update product: {e}")
        await message.answer(
            "❌ Yangilashda xatolik yuz berdi.",
            reply_markup=get_admin_keyboard()
        )
    
    await state.clear()

@dp.message(EditProductState.confirm, F.text == "❌ Yo'q")
async def edit_confirm_no(message: Message, state: FSMContext):
    """Don't save edit"""
    await message.answer(
        "❌ Yangilash bekor qilindi.",
        reply_markup=get_admin_keyboard()
    )
    await state.clear()

# ============== STATISTICS ==============

@dp.message(F.text == "📊 Statistika")
async def show_statistics(message: Message, state: FSMContext):
    """Show statistics"""
    if message.from_user.id not in ADMIN_IDS:
        return
    
    await state.clear()
    stats = db.get_statistics()
    
    text = f"""
📊 <b>Bot Statistikasi</b>

🚪 <b>Mahsulotlar:</b>
• Jami Mahsulotlar: <b>{stats['total_products']}</b>

📦 <b>Buyurtmalar:</b>
• Jami Buyurtmalar: <b>{stats['total_orders']}</b>
• Bugungi Buyurtmalar: <b>{stats['orders_today']}</b>
• Kutilayotgan: <b>{stats['pending_orders']}</b>
• Qabul qilingan: <b>{stats['accepted_orders']}</b>
• Rad etilgan: <b>{stats['rejected_orders']}</b>
"""
    
    await message.answer(text, reply_markup=get_admin_keyboard(), parse_mode="HTML")

# =============================================================================
# ORDER ADMIN CALLBACKS
# =============================================================================

@dp.callback_query(F.data.startswith("accept_order:"))
async def accept_order_callback(callback: CallbackQuery):
    """Accept order"""
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("Kirish taqiqlangan!", show_alert=True)
        return
    
    order_id = int(callback.data.split(":")[1])
    
    if db.update_order_status(order_id, 'accepted'):
        await callback.message.edit_text(
            callback.message.text + "\n\n✅ <b>BUYURTMA QABUL QILINDI</b>",
            parse_mode="HTML"
        )
        
        # Notify customer
        order = db.get_order(order_id)
        if order:
            try:
                await bot.send_message(
                    order['user_id'],
                    f"✅ <b>Yaxshi yangilik!</b>\n\n"
                    f"Sizning buyurtmangiz <code>#{order_id}</code> <b>qabul qilindi</b>!\n"
                    f"Yetkazib berish bo'yicha tez orada siz bilan bog'lanamiz.",
                    parse_mode="HTML"
                )
            except Exception as e:
                logger.error(f"Failed to notify customer: {e}")
        
        await callback.answer("Buyurtma qabul qilindi!")
    else:
        await callback.answer("Buyurtmani qabul qilishda xatolik!", show_alert=True)

@dp.callback_query(F.data.startswith("reject_order:"))
async def reject_order_callback(callback: CallbackQuery):
    """Reject order"""
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("Kirish taqiqlangan!", show_alert=True)
        return
    
    order_id = int(callback.data.split(":")[1])
    
    if db.update_order_status(order_id, 'rejected'):
        await callback.message.edit_text(
            callback.message.text + "\n\n❌ <b>BUYURTMA RAD ETILDI</b>",
            parse_mode="HTML"
        )
        
        # Notify customer
        order = db.get_order(order_id)
        if order:
            try:
                await bot.send_message(
                    order['user_id'],
                    f"❌ <b>Buyurtma holati</b>\n\n"
                    f"Afsuski, sizning buyurtmangiz <code>#{order_id}</code> bekor qilindi.\n"
                    f"Qo'shimcha ma'lumot uchun biz bilan bog'laning.",
                    parse_mode="HTML"
                )
            except Exception as e:
                logger.error(f"Failed to notify customer: {e}")
        
        await callback.answer("Buyurtma rad etildi!")
    else:
        await callback.answer("Buyurtmani rad etishda xatolik!", show_alert=True)

# =============================================================================
# ERROR HANDLERS
# =============================================================================

@dp.error()
async def error_handler(event: ErrorEvent):
    """Global error handler"""
    logger.error(f"Update {event.update} caused error {event.exception}")
    
    update = event.update
    try:
        if hasattr(update, 'message') and isinstance(update.message, Message):
            await update.message.answer(
                "❌ Xatolik yuz berdi. Iltimos, keyinroq urinib ko'ring.",
                reply_markup=get_main_menu_keyboard(update.message.from_user.id)
            )
        elif hasattr(update, 'callback_query') and isinstance(update.callback_query, CallbackQuery):
            await update.callback_query.answer("Xatolik yuz berdi!", show_alert=True)
    except:
        pass
    
    return True

# =============================================================================
# MAIN FUNCTION
# =============================================================================

async def main():
    """Main entry point"""
    logger.info("Starting Door Store Bot...")
    
    # Drop pending updates on startup
    await bot.delete_webhook(drop_pending_updates=True)
    
    logger.info("Bot started successfully!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped!")
    except Exception as e:
        logger.error(f"Fatal error: {e}")
