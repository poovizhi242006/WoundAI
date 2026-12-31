-- WoundScan AI - MySQL schema (8.0+).
-- The app also creates these tables automatically on first start (SQLAlchemy create_all);
-- this script is for DBAs who provision the database by hand.

CREATE DATABASE IF NOT EXISTS woundscan CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE woundscan;

CREATE TABLE IF NOT EXISTS users (
  id            INT AUTO_INCREMENT PRIMARY KEY,
  name          VARCHAR(120) NOT NULL,
  email         VARCHAR(190) NOT NULL UNIQUE,
  password_hash VARCHAR(128) NOT NULL,
  role          VARCHAR(20)  NOT NULL DEFAULT 'doctor',
  created_at    DATETIME     DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS patients (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  doctor_id  INT          NOT NULL,
  mrn        VARCHAR(40)  NOT NULL,
  name       VARCHAR(120) NOT NULL,
  dob        DATE,
  sex        VARCHAR(10),
  diabetic   BOOLEAN DEFAULT FALSE,
  notes      TEXT,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT uq_patient_mrn UNIQUE (doctor_id, mrn),
  CONSTRAINT fk_patient_doctor FOREIGN KEY (doctor_id) REFERENCES users(id),
  INDEX ix_patients_doctor (doctor_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS wounds (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  patient_id INT         NOT NULL,
  label      VARCHAR(80) NOT NULL,
  location   VARCHAR(120),
  etiology   VARCHAR(60),
  onset_date DATE,
  status     VARCHAR(20) NOT NULL DEFAULT 'active',
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_wound_patient FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE,
  INDEX ix_wounds_patient (patient_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS scaffold_treatments (
  id                INT AUTO_INCREMENT PRIMARY KEY,
  wound_id          INT         NOT NULL,
  applied_on        DATE        NOT NULL,
  event             VARCHAR(20) NOT NULL DEFAULT 'application',  -- application / reapplication / removal
  product           VARCHAR(120),
  lot_number        VARCHAR(60),
  collagen_pct      INT,
  alginate_pct      INT,
  scaffold_size_cm2 FLOAT,
  exudate           VARCHAR(20),   -- none / low / moderate / high
  infection_signs   BOOLEAN DEFAULT FALSE,
  pain_score        INT,           -- 0-10
  notes             TEXT,
  created_by        INT,
  created_at        DATETIME DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_tx_wound FOREIGN KEY (wound_id) REFERENCES wounds(id) ON DELETE CASCADE,
  CONSTRAINT fk_tx_user  FOREIGN KEY (created_by) REFERENCES users(id),
  INDEX ix_tx_wound (wound_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS scans (
  id              INT AUTO_INCREMENT PRIMARY KEY,
  wound_id        INT          NOT NULL,
  taken_at        DATETIME     NOT NULL,
  image_path      VARCHAR(255) NOT NULL,
  mask_path       VARCHAR(255),
  overlay_path    VARCHAR(255),
  px_per_cm       FLOAT        NOT NULL,
  method          VARCHAR(30),
  confidence      FLOAT,
  area_cm2        FLOAT,
  perimeter_cm    FLOAT,
  length_cm       FLOAT,
  width_cm        FLOAT,
  granulation_pct FLOAT,
  slough_pct      FLOAT,
  necrotic_pct    FLOAT,
  epithelial_pct  FLOAT,
  notes           TEXT,
  created_by      INT,
  created_at      DATETIME DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_scan_wound FOREIGN KEY (wound_id) REFERENCES wounds(id) ON DELETE CASCADE,
  CONSTRAINT fk_scan_user  FOREIGN KEY (created_by) REFERENCES users(id),
  INDEX ix_scans_wound_time (wound_id, taken_at)
) ENGINE=InnoDB;

-- Application user (change the password):
-- CREATE USER 'woundscan'@'localhost' IDENTIFIED BY 'change-me';
-- GRANT SELECT, INSERT, UPDATE, DELETE ON woundscan.* TO 'woundscan'@'localhost';
