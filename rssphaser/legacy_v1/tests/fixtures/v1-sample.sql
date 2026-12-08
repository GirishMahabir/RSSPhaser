/*M!999999\- enable the sandbox mode */ 
-- MariaDB dump 10.19  Distrib 10.11.14-MariaDB, for debian-linux-gnu (x86_64)
--
-- Host: localhost    Database: v1_fixture_build
-- ------------------------------------------------------
-- Server version	10.11.14-MariaDB-0ubuntu0.24.04.1

/*!40101 SET @OLD_CHARACTER_SET_CLIENT=@@CHARACTER_SET_CLIENT */;
/*!40101 SET @OLD_CHARACTER_SET_RESULTS=@@CHARACTER_SET_RESULTS */;
/*!40101 SET @OLD_COLLATION_CONNECTION=@@COLLATION_CONNECTION */;
/*!40101 SET NAMES utf8mb4 */;
/*!40103 SET @OLD_TIME_ZONE=@@TIME_ZONE */;
/*!40103 SET TIME_ZONE='+00:00' */;
/*!40014 SET @OLD_UNIQUE_CHECKS=@@UNIQUE_CHECKS, UNIQUE_CHECKS=0 */;
/*!40014 SET @OLD_FOREIGN_KEY_CHECKS=@@FOREIGN_KEY_CHECKS, FOREIGN_KEY_CHECKS=0 */;
/*!40101 SET @OLD_SQL_MODE=@@SQL_MODE, SQL_MODE='NO_AUTO_VALUE_ON_ZERO' */;
/*!40111 SET @OLD_SQL_NOTES=@@SQL_NOTES, SQL_NOTES=0 */;

--
-- Current Database: `v1_fixture_build`
--

CREATE DATABASE /*!32312 IF NOT EXISTS*/ `v1_fixture_build` /*!40100 DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci */;

USE `v1_fixture_build`;

--
-- Table structure for table `app_state`
--

DROP TABLE IF EXISTS `app_state`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `app_state` (
  `key` varchar(64) NOT NULL,
  `value` varchar(512) NOT NULL,
  PRIMARY KEY (`key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `app_state`
--

LOCK TABLES `app_state` WRITE;
/*!40000 ALTER TABLE `app_state` DISABLE KEYS */;
INSERT INTO `app_state` VALUES ('initialized','1');
INSERT INTO `app_state` VALUES ('poll_interval_minutes','20');
INSERT INTO `app_state` VALUES ('retention_max_matches','500');
/*!40000 ALTER TABLE `app_state` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `keywords`
--

DROP TABLE IF EXISTS `keywords`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `keywords` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `term` varchar(512) NOT NULL,
  `mode` varchar(16) NOT NULL,
  `enabled` tinyint(1) NOT NULL,
  `created_at` datetime NOT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB AUTO_INCREMENT=4 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `keywords`
--

LOCK TABLES `keywords` WRITE;
/*!40000 ALTER TABLE `keywords` DISABLE KEYS */;
INSERT INTO `keywords` VALUES (1,'ransomware','word',1,'2026-03-01 10:00:00');
INSERT INTO `keywords` VALUES (2,'CVE-','contains',1,'2026-03-01 10:00:00');
INSERT INTO `keywords` VALUES (3,'phishing','word',0,'2026-03-01 10:00:00');
/*!40000 ALTER TABLE `keywords` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `matches`
--

DROP TABLE IF EXISTS `matches`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `matches` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `source_id` int(11) NOT NULL,
  `dedup_id` varchar(255) NOT NULL,
  `title` varchar(1024) NOT NULL,
  `link` varchar(2048) NOT NULL,
  `body` text DEFAULT NULL,
  `author` varchar(255) DEFAULT NULL,
  `source_name` varchar(255) DEFAULT NULL,
  `published_at` datetime DEFAULT NULL,
  `fetched_at` datetime NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_matches_dedup_id` (`dedup_id`),
  KEY `ix_matches_published_at` (`published_at`),
  KEY `ix_matches_fetched_at` (`fetched_at`)
) ENGINE=InnoDB AUTO_INCREMENT=7 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `matches`
--

LOCK TABLES `matches` WRITE;
/*!40000 ALTER TABLE `matches` DISABLE KEYS */;
INSERT INTO `matches` VALUES (1,1,'news-001','Ransomware gang hits a hospital','https://example.org/items/news-001','<p>Ransomware gang hits a hospital.</p>','Example Author','Example News','2026-03-01 09:01:00','2026-03-01 10:01:00');
INSERT INTO `matches` VALUES (2,1,'news-002','New CVE-2026-0001 disclosed','https://example.org/items/news-002','<p>New CVE-2026-0001 disclosed.</p>','Example Author','Example News','2026-03-01 09:02:00','2026-03-01 10:02:00');
INSERT INTO `matches` VALUES (3,2,'sec-001','Phishing kit analysis','https://example.org/items/sec-001','<p>Phishing kit analysis.</p>','Example Author','Example Security','2026-03-01 09:03:00','2026-03-01 10:03:00');
INSERT INTO `matches` VALUES (4,2,'sec-002','Ransomware leak site taken down','https://example.org/items/sec-002','<p>Ransomware leak site taken down.</p>','Example Author','Example Security','2026-03-01 09:04:00','2026-03-01 10:04:00');
INSERT INTO `matches` VALUES (5,3,'gone-001','Ransomware report from a deleted source','https://example.org/items/gone-001','<p>Ransomware report from a deleted source.</p>','Example Author','Removed Source','2026-03-01 09:05:00','2026-03-01 10:05:00');
INSERT INTO `matches` VALUES (6,3,'gone-002','CVE-2026-0002 patch notes','https://example.org/items/gone-002','<p>CVE-2026-0002 patch notes.</p>','Example Author','Removed Source','2026-03-01 09:06:00','2026-03-01 10:06:00');
/*!40000 ALTER TABLE `matches` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `sources`
--

DROP TABLE IF EXISTS `sources`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `sources` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `name` varchar(255) NOT NULL,
  `url` varchar(1024) NOT NULL,
  `enabled` tinyint(1) NOT NULL,
  `etag` varchar(512) DEFAULT NULL,
  `last_modified` varchar(255) DEFAULT NULL,
  `last_poll_at` datetime DEFAULT NULL,
  `last_duration_ms` int(11) DEFAULT NULL,
  `last_status` varchar(32) DEFAULT NULL,
  `last_error` text DEFAULT NULL,
  `last_match_count` int(11) NOT NULL,
  `created_at` datetime NOT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB AUTO_INCREMENT=3 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `sources`
--

LOCK TABLES `sources` WRITE;
/*!40000 ALTER TABLE `sources` DISABLE KEYS */;
INSERT INTO `sources` VALUES (1,'Example News','https://news.example.org/feed.xml',1,NULL,NULL,NULL,NULL,NULL,NULL,0,'2026-03-01 10:00:00');
INSERT INTO `sources` VALUES (2,'Example Security','https://security.example.com/rss',0,NULL,NULL,NULL,NULL,NULL,NULL,0,'2026-03-01 10:00:00');
/*!40000 ALTER TABLE `sources` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Dumping routines for database 'v1_fixture_build'
--
/*!40103 SET TIME_ZONE=@OLD_TIME_ZONE */;

/*!40101 SET SQL_MODE=@OLD_SQL_MODE */;
/*!40014 SET FOREIGN_KEY_CHECKS=@OLD_FOREIGN_KEY_CHECKS */;
/*!40014 SET UNIQUE_CHECKS=@OLD_UNIQUE_CHECKS */;
/*!40101 SET CHARACTER_SET_CLIENT=@OLD_CHARACTER_SET_CLIENT */;
/*!40101 SET CHARACTER_SET_RESULTS=@OLD_CHARACTER_SET_RESULTS */;
/*!40101 SET COLLATION_CONNECTION=@OLD_COLLATION_CONNECTION */;
/*!40111 SET SQL_NOTES=@OLD_SQL_NOTES */;

-- Dump completed
