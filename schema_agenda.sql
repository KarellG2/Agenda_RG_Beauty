-- RG Beauty | Esquema inicial completo para MySQL 8.0.
-- Generado desde las migraciones actuales aplicadas sobre una base vacía.
-- Ejecutar en una instalación nueva y con detención al primer error.
-- Si el nombre ya existe, cambia el nombre en CREATE DATABASE y USE.
-- Incluye tablas y metadatos de Django, grupos y permisos iniciales.
-- El esquema empieza sin usuarios, reservas, contactos ni pagos.

CREATE DATABASE `sistema_reservas`
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;
USE `sistema_reservas`;

SET NAMES utf8mb4;
SET @RG_BEAUTY_FK_ANTERIOR = @@SESSION.FOREIGN_KEY_CHECKS;
SET SESSION FOREIGN_KEY_CHECKS = 0;

-- Tablas, índices, restricciones y columnas generadas.
CREATE TABLE `agenda_bloqueoagenda` (
  `id` int NOT NULL AUTO_INCREMENT,
  `desde` time(6) DEFAULT NULL,
  `hasta` time(6) DEFAULT NULL,
  `motivo` varchar(120) COLLATE utf8mb4_unicode_ci NOT NULL,
  `dia_id` date NOT NULL,
  `personal_id` int DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `agenda_bloqueoagenda_dia_id_a90875c3_fk_agenda_diaagenda_fecha` (`dia_id`),
  KEY `agenda_bloqueoagenda_personal_id_e250deee_fk_personal_` (`personal_id`),
  CONSTRAINT `agenda_bloqueoagenda_dia_id_a90875c3_fk_agenda_diaagenda_fecha` FOREIGN KEY (`dia_id`) REFERENCES `agenda_diaagenda` (`fecha`),
  CONSTRAINT `agenda_bloqueoagenda_personal_id_e250deee_fk_personal_` FOREIGN KEY (`personal_id`) REFERENCES `personal` (`id_personal`),
  CONSTRAINT `bloqueo_agenda_intervalo_valido` CHECK ((((`desde` is null) and (`hasta` is null)) or ((`desde` is not null) and (`desde` < `hasta`) and (`hasta` is not null))))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `agenda_codigoclientesms` (
  `telefono_hash` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `referencia` char(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `codigo_hash` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `vence_en` datetime(6) DEFAULT NULL,
  `ultimo_envio` datetime(6) DEFAULT NULL,
  `ventana` datetime(6) NOT NULL,
  `envios` smallint unsigned NOT NULL,
  `intentos` smallint unsigned NOT NULL,
  PRIMARY KEY (`telefono_hash`),
  KEY `agenda_codigoclientesms_ultimo_envio_3469e937` (`ultimo_envio`),
  CONSTRAINT `agenda_codigoclientesms_chk_1` CHECK ((`envios` >= 0)),
  CONSTRAINT `agenda_codigoclientesms_chk_2` CHECK ((`intentos` >= 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `agenda_configuracionabono` (
  `id` smallint unsigned NOT NULL,
  `porcentaje` smallint unsigned NOT NULL,
  PRIMARY KEY (`id`),
  CONSTRAINT `agenda_configuracionabono_chk_1` CHECK ((`id` >= 0)),
  CONSTRAINT `agenda_configuracionabono_chk_2` CHECK ((`porcentaje` >= 0)),
  CONSTRAINT `configuracion_abono_unica_valida` CHECK (((`id` = 1) and (`porcentaje` >= 1) and (`porcentaje` <= 100)))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `agenda_configuracioncorreos` (
  `id` smallint unsigned NOT NULL,
  `activa` tinyint(1) NOT NULL,
  `eventos` json NOT NULL,
  `anticipacion_recordatorio` smallint unsigned NOT NULL,
  `unidad_recordatorio` varchar(7) COLLATE utf8mb4_unicode_ci NOT NULL,
  PRIMARY KEY (`id`),
  CONSTRAINT `agenda_configuracioncorr_anticipacion_recordatori_c2831a6b_check` CHECK ((`anticipacion_recordatorio` >= 0)),
  CONSTRAINT `agenda_configuracioncorreos_chk_1` CHECK ((`id` >= 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `agenda_correoagenda` (
  `id` char(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `clave` varchar(120) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `evento` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `estado` varchar(12) COLLATE utf8mb4_unicode_ci NOT NULL,
  `asunto` varchar(150) COLLATE utf8mb4_unicode_ci NOT NULL,
  `mensaje` longtext COLLATE utf8mb4_unicode_ci NOT NULL,
  `creado` datetime(6) NOT NULL,
  `proximo_intento` datetime(6) NOT NULL,
  `intentos` smallint unsigned NOT NULL,
  `enviado_en` datetime(6) DEFAULT NULL,
  `cliente_id` int DEFAULT NULL,
  `reserva_id` int DEFAULT NULL,
  `usuario_id` int DEFAULT NULL,
  `destinatario` varchar(254) COLLATE utf8mb4_unicode_ci NOT NULL,
  `detalle_error` varchar(160) COLLATE utf8mb4_unicode_ci NOT NULL,
  `ultimo_intento` datetime(6) DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `clave` (`clave`),
  KEY `agenda_correoagenda_cliente_id_763ad854_fk_cliente_id_cliente` (`cliente_id`),
  KEY `agenda_correoagenda_reserva_id_564814fd_fk_reserva_id_reserva` (`reserva_id`),
  KEY `agenda_correoagenda_usuario_id_6495cadd_fk_auth_user_id` (`usuario_id`),
  KEY `correo_pendientes_idx` (`estado`,`proximo_intento`),
  KEY `agenda_correoagenda_enviado_en_0ab02ec0` (`enviado_en`),
  CONSTRAINT `agenda_correoagenda_cliente_id_763ad854_fk_cliente_id_cliente` FOREIGN KEY (`cliente_id`) REFERENCES `cliente` (`id_cliente`),
  CONSTRAINT `agenda_correoagenda_reserva_id_564814fd_fk_reserva_id_reserva` FOREIGN KEY (`reserva_id`) REFERENCES `reserva` (`id_reserva`),
  CONSTRAINT `agenda_correoagenda_usuario_id_6495cadd_fk_auth_user_id` FOREIGN KEY (`usuario_id`) REFERENCES `auth_user` (`id`),
  CONSTRAINT `agenda_correoagenda_chk_1` CHECK ((`intentos` >= 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `agenda_diaagenda` (
  `fecha` date NOT NULL,
  PRIMARY KEY (`fecha`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `agenda_limitediariosms` (
  `fecha` date NOT NULL,
  `envios` int unsigned NOT NULL,
  PRIMARY KEY (`fecha`),
  CONSTRAINT `agenda_limitediariosms_chk_1` CHECK ((`envios` >= 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `agenda_pagosaldomercadopago` (
  `id` int NOT NULL AUTO_INCREMENT,
  `referencia` char(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `preferencia_id` varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL,
  `enlace` varchar(500) COLLATE utf8mb4_unicode_ci NOT NULL,
  `vence_en` datetime(6) NOT NULL,
  `saldo` decimal(10,2) NOT NULL,
  `importe` bigint unsigned NOT NULL,
  `pago_mercado_pago` varchar(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `abono_id` int NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `referencia` (`referencia`),
  UNIQUE KEY `abono_id` (`abono_id`),
  UNIQUE KEY `pago_mercado_pago` (`pago_mercado_pago`),
  CONSTRAINT `agenda_pagosaldomerc_abono_id_24f33be6_fk_pago_abon` FOREIGN KEY (`abono_id`) REFERENCES `pago_abono` (`id_abono`),
  CONSTRAINT `agenda_pagosaldomercadopago_chk_1` CHECK ((`importe` >= 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `agenda_programacionrespaldo` (
  `id` smallint unsigned NOT NULL,
  `activa` tinyint(1) NOT NULL,
  `cada_horas` smallint unsigned NOT NULL,
  `proximo` datetime(6) DEFAULT NULL,
  `reintentar_desde` datetime(6) DEFAULT NULL,
  `ejecucion` char(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `iniciada` datetime(6) DEFAULT NULL,
  `ultima_revision` datetime(6) DEFAULT NULL,
  `fallo_reciente` tinyint(1) NOT NULL,
  PRIMARY KEY (`id`),
  CONSTRAINT `agenda_programacionrespaldo_chk_1` CHECK ((`id` >= 0)),
  CONSTRAINT `agenda_programacionrespaldo_chk_2` CHECK ((`cada_horas` >= 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `agenda_respaldoprogramado` (
  `id` int NOT NULL AUTO_INCREMENT,
  `archivo` varchar(160) COLLATE utf8mb4_unicode_ci NOT NULL,
  `fecha` datetime(6) NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `archivo` (`archivo`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `auth_group` (
  `id` int NOT NULL AUTO_INCREMENT,
  `name` varchar(150) COLLATE utf8mb4_unicode_ci NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `name` (`name`)
) ENGINE=InnoDB AUTO_INCREMENT=4 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `auth_group_permissions` (
  `id` int NOT NULL AUTO_INCREMENT,
  `group_id` int NOT NULL,
  `permission_id` int NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `auth_group_permissions_group_id_permission_id_0cd325b0_uniq` (`group_id`,`permission_id`),
  KEY `auth_group_permissio_permission_id_84c5c92e_fk_auth_perm` (`permission_id`),
  CONSTRAINT `auth_group_permissio_permission_id_84c5c92e_fk_auth_perm` FOREIGN KEY (`permission_id`) REFERENCES `auth_permission` (`id`),
  CONSTRAINT `auth_group_permissions_group_id_b120cbf9_fk_auth_group_id` FOREIGN KEY (`group_id`) REFERENCES `auth_group` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `auth_permission` (
  `id` int NOT NULL AUTO_INCREMENT,
  `name` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `content_type_id` int NOT NULL,
  `codename` varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `auth_permission_content_type_id_codename_01ab375a_uniq` (`content_type_id`,`codename`),
  CONSTRAINT `auth_permission_content_type_id_2f476e4b_fk_django_co` FOREIGN KEY (`content_type_id`) REFERENCES `django_content_type` (`id`)
) ENGINE=InnoDB AUTO_INCREMENT=145 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `auth_user` (
  `id` int NOT NULL AUTO_INCREMENT,
  `password` varchar(128) COLLATE utf8mb4_unicode_ci NOT NULL,
  `last_login` datetime(6) DEFAULT NULL,
  `is_superuser` tinyint(1) NOT NULL,
  `username` varchar(150) COLLATE utf8mb4_unicode_ci NOT NULL,
  `first_name` varchar(150) COLLATE utf8mb4_unicode_ci NOT NULL,
  `last_name` varchar(150) COLLATE utf8mb4_unicode_ci NOT NULL,
  `email` varchar(254) COLLATE utf8mb4_unicode_ci NOT NULL,
  `is_staff` tinyint(1) NOT NULL,
  `is_active` tinyint(1) NOT NULL,
  `date_joined` datetime(6) NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `username` (`username`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `auth_user_groups` (
  `id` int NOT NULL AUTO_INCREMENT,
  `user_id` int NOT NULL,
  `group_id` int NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `auth_user_groups_user_id_group_id_94350c0c_uniq` (`user_id`,`group_id`),
  KEY `auth_user_groups_group_id_97559544_fk_auth_group_id` (`group_id`),
  CONSTRAINT `auth_user_groups_group_id_97559544_fk_auth_group_id` FOREIGN KEY (`group_id`) REFERENCES `auth_group` (`id`),
  CONSTRAINT `auth_user_groups_user_id_6a12ed8b_fk_auth_user_id` FOREIGN KEY (`user_id`) REFERENCES `auth_user` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `auth_user_user_permissions` (
  `id` int NOT NULL AUTO_INCREMENT,
  `user_id` int NOT NULL,
  `permission_id` int NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `auth_user_user_permissions_user_id_permission_id_14a6b632_uniq` (`user_id`,`permission_id`),
  KEY `auth_user_user_permi_permission_id_1fbb5f2c_fk_auth_perm` (`permission_id`),
  CONSTRAINT `auth_user_user_permi_permission_id_1fbb5f2c_fk_auth_perm` FOREIGN KEY (`permission_id`) REFERENCES `auth_permission` (`id`),
  CONSTRAINT `auth_user_user_permissions_user_id_a95ead1b_fk_auth_user_id` FOREIGN KEY (`user_id`) REFERENCES `auth_user` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `axes_accessattempt` (
  `id` int NOT NULL AUTO_INCREMENT,
  `user_agent` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `ip_address` char(39) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `username` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `http_accept` varchar(1025) COLLATE utf8mb4_unicode_ci NOT NULL,
  `path_info` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `attempt_time` datetime(6) NOT NULL,
  `get_data` longtext COLLATE utf8mb4_unicode_ci NOT NULL,
  `post_data` longtext COLLATE utf8mb4_unicode_ci NOT NULL,
  `failures_since_start` int unsigned NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `axes_accessattempt_username_ip_address_user_agent_8ea22282_uniq` (`username`,`ip_address`,`user_agent`),
  KEY `axes_accessattempt_ip_address_10922d9c` (`ip_address`),
  KEY `axes_accessattempt_user_agent_ad89678b` (`user_agent`),
  KEY `axes_accessattempt_username_3f2d4ca0` (`username`),
  CONSTRAINT `axes_accessattempt_chk_1` CHECK ((`failures_since_start` >= 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `axes_accessattemptexpiration` (
  `access_attempt_id` int NOT NULL,
  `expires_at` datetime(6) NOT NULL,
  PRIMARY KEY (`access_attempt_id`),
  CONSTRAINT `axes_accessattemptex_access_attempt_id_6b73a47a_fk_axes_acce` FOREIGN KEY (`access_attempt_id`) REFERENCES `axes_accessattempt` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `axes_accessfailurelog` (
  `id` int NOT NULL AUTO_INCREMENT,
  `user_agent` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `ip_address` char(39) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `username` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `http_accept` varchar(1025) COLLATE utf8mb4_unicode_ci NOT NULL,
  `path_info` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `attempt_time` datetime(6) NOT NULL,
  `locked_out` tinyint(1) NOT NULL,
  PRIMARY KEY (`id`),
  KEY `axes_accessfailurelog_user_agent_ea145dda` (`user_agent`),
  KEY `axes_accessfailurelog_ip_address_2e9f5a7f` (`ip_address`),
  KEY `axes_accessfailurelog_username_a8b7e8a4` (`username`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `axes_accesslog` (
  `id` int NOT NULL AUTO_INCREMENT,
  `user_agent` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `ip_address` char(39) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `username` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `http_accept` varchar(1025) COLLATE utf8mb4_unicode_ci NOT NULL,
  `path_info` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `attempt_time` datetime(6) NOT NULL,
  `logout_time` datetime(6) DEFAULT NULL,
  `session_hash` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  PRIMARY KEY (`id`),
  KEY `axes_accesslog_ip_address_86b417e5` (`ip_address`),
  KEY `axes_accesslog_user_agent_0e659004` (`user_agent`),
  KEY `axes_accesslog_username_df93064b` (`username`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `categoria_servicio` (
  `id_categoria` int NOT NULL AUTO_INCREMENT,
  `nombre` varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL,
  `descripcion` longtext COLLATE utf8mb4_unicode_ci NOT NULL,
  PRIMARY KEY (`id_categoria`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `cliente` (
  `id_cliente` int NOT NULL AUTO_INCREMENT,
  `nombre_c` varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL,
  `telefono` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL,
  `correo` varchar(150) COLLATE utf8mb4_unicode_ci NOT NULL,
  `usuario_id` int DEFAULT NULL,
  `correo_identidad` varchar(150) COLLATE utf8mb4_unicode_ci GENERATED ALWAYS AS (nullif(lower(trim(`correo`)),_utf8mb4'')) STORED,
  `telefono_identidad` varchar(20) COLLATE utf8mb4_unicode_ci GENERATED ALWAYS AS (nullif(replace(replace(replace(`telefono`,_utf8mb4' ',_utf8mb4''),_utf8mb4'-',_utf8mb4''),_utf8mb4'+',_utf8mb4''),_utf8mb4'')) STORED,
  PRIMARY KEY (`id_cliente`),
  UNIQUE KEY `usuario_id` (`usuario_id`),
  UNIQUE KEY `correo_identidad` (`correo_identidad`),
  UNIQUE KEY `telefono_identidad` (`telefono_identidad`),
  CONSTRAINT `cliente_usuario_id_ff892797_fk_auth_user_id` FOREIGN KEY (`usuario_id`) REFERENCES `auth_user` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `confirmacion_profesional` (
  `usuario_id` int NOT NULL,
  `fecha` datetime(6) NOT NULL,
  PRIMARY KEY (`usuario_id`),
  CONSTRAINT `confirmacion_profesional_usuario_id_d8c0a656_fk_auth_user_id` FOREIGN KEY (`usuario_id`) REFERENCES `auth_user` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `django_admin_log` (
  `id` int NOT NULL AUTO_INCREMENT,
  `action_time` datetime(6) NOT NULL,
  `object_id` longtext COLLATE utf8mb4_unicode_ci,
  `object_repr` varchar(200) COLLATE utf8mb4_unicode_ci NOT NULL,
  `action_flag` smallint unsigned NOT NULL,
  `change_message` longtext COLLATE utf8mb4_unicode_ci NOT NULL,
  `content_type_id` int DEFAULT NULL,
  `user_id` int NOT NULL,
  PRIMARY KEY (`id`),
  KEY `django_admin_log_content_type_id_c4bce8eb_fk_django_co` (`content_type_id`),
  KEY `django_admin_log_user_id_c564eba6_fk_auth_user_id` (`user_id`),
  CONSTRAINT `django_admin_log_content_type_id_c4bce8eb_fk_django_co` FOREIGN KEY (`content_type_id`) REFERENCES `django_content_type` (`id`),
  CONSTRAINT `django_admin_log_user_id_c564eba6_fk_auth_user_id` FOREIGN KEY (`user_id`) REFERENCES `auth_user` (`id`),
  CONSTRAINT `django_admin_log_chk_1` CHECK ((`action_flag` >= 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `django_content_type` (
  `id` int NOT NULL AUTO_INCREMENT,
  `app_label` varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL,
  `model` varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `django_content_type_app_label_model_76bd3d3b_uniq` (`app_label`,`model`)
) ENGINE=InnoDB AUTO_INCREMENT=37 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `django_migrations` (
  `id` int NOT NULL AUTO_INCREMENT,
  `app` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `name` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `applied` datetime(6) NOT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB AUTO_INCREMENT=59 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `django_session` (
  `session_key` varchar(40) COLLATE utf8mb4_unicode_ci NOT NULL,
  `session_data` longtext COLLATE utf8mb4_unicode_ci NOT NULL,
  `expire_date` datetime(6) NOT NULL,
  PRIMARY KEY (`session_key`),
  KEY `django_session_expire_date_a5c62663` (`expire_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `etiqueta` (
  `id_etiqueta` int NOT NULL AUTO_INCREMENT,
  `nombre` varchar(50) COLLATE utf8mb4_unicode_ci NOT NULL,
  `color` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL,
  PRIMARY KEY (`id_etiqueta`),
  UNIQUE KEY `nombre` (`nombre`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `lectura_notificaciones` (
  `usuario_id` int NOT NULL,
  `leidas_hasta` datetime(6) NOT NULL,
  PRIMARY KEY (`usuario_id`),
  CONSTRAINT `lectura_notificaciones_usuario_id_1905620d_fk_auth_user_id` FOREIGN KEY (`usuario_id`) REFERENCES `auth_user` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `notificacion` (
  `id_notificacion` int NOT NULL AUTO_INCREMENT,
  `mensaje` longtext COLLATE utf8mb4_unicode_ci NOT NULL,
  `fecha` datetime(6) NOT NULL,
  `tipo` varchar(50) COLLATE utf8mb4_unicode_ci NOT NULL,
  `id_cliente` int NOT NULL,
  `id_reserva` int NOT NULL,
  PRIMARY KEY (`id_notificacion`),
  KEY `notificacion_id_cliente_22959eac_fk_cliente_id_cliente` (`id_cliente`),
  KEY `notificacion_id_reserva_bdfb628e_fk_reserva_id_reserva` (`id_reserva`),
  CONSTRAINT `notificacion_id_cliente_22959eac_fk_cliente_id_cliente` FOREIGN KEY (`id_cliente`) REFERENCES `cliente` (`id_cliente`),
  CONSTRAINT `notificacion_id_reserva_bdfb628e_fk_reserva_id_reserva` FOREIGN KEY (`id_reserva`) REFERENCES `reserva` (`id_reserva`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `oficio` (
  `id_oficio` int NOT NULL AUTO_INCREMENT,
  `nombre_oficio` varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL,
  `descripcion` longtext COLLATE utf8mb4_unicode_ci NOT NULL,
  PRIMARY KEY (`id_oficio`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `oficio_personal` (
  `id_oficio_personal` int NOT NULL AUTO_INCREMENT,
  `id_oficio` int NOT NULL,
  `id_personal` int NOT NULL,
  PRIMARY KEY (`id_oficio_personal`),
  KEY `oficio_personal_id_oficio_ec7c0cfb_fk_oficio_id_oficio` (`id_oficio`),
  KEY `oficio_personal_id_personal_41fd48a9_fk_personal_id_personal` (`id_personal`),
  CONSTRAINT `oficio_personal_id_oficio_ec7c0cfb_fk_oficio_id_oficio` FOREIGN KEY (`id_oficio`) REFERENCES `oficio` (`id_oficio`),
  CONSTRAINT `oficio_personal_id_personal_41fd48a9_fk_personal_id_personal` FOREIGN KEY (`id_personal`) REFERENCES `personal` (`id_personal`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `pago_abono` (
  `id_abono` int NOT NULL AUTO_INCREMENT,
  `valor` decimal(10,2) NOT NULL,
  `fecha` date NOT NULL,
  `pago_mercado_pago` varchar(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `simulado` tinyint(1) NOT NULL,
  `saldo_pagado` decimal(10,2) NOT NULL,
  PRIMARY KEY (`id_abono`),
  UNIQUE KEY `pago_mercado_pago` (`pago_mercado_pago`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `personal` (
  `id_personal` int NOT NULL AUTO_INCREMENT,
  `nombre` varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL,
  `credenciales` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `años_experiencia` int unsigned NOT NULL,
  `id_rol` int NOT NULL,
  `usuario_id` int DEFAULT NULL,
  PRIMARY KEY (`id_personal`),
  UNIQUE KEY `usuario_id` (`usuario_id`),
  KEY `personal_id_rol_ce5f7404_fk_rol_id_rol` (`id_rol`),
  CONSTRAINT `personal_id_rol_ce5f7404_fk_rol_id_rol` FOREIGN KEY (`id_rol`) REFERENCES `rol` (`id_rol`),
  CONSTRAINT `personal_usuario_id_0f2b7609_fk_auth_user_id` FOREIGN KEY (`usuario_id`) REFERENCES `auth_user` (`id`),
  CONSTRAINT `personal_chk_1` CHECK ((`años_experiencia` >= 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `registros_auditoria` (
  `id_registro` int NOT NULL AUTO_INCREMENT,
  `accion` longtext COLLATE utf8mb4_unicode_ci NOT NULL,
  `fecha` datetime(6) NOT NULL,
  `id_personal` int DEFAULT NULL,
  `cliente_responsable_id` int DEFAULT NULL,
  `reserva_numero` int unsigned DEFAULT NULL,
  `responsable` varchar(150) COLLATE utf8mb4_unicode_ci NOT NULL,
  PRIMARY KEY (`id_registro`),
  KEY `registros_auditoria_id_personal_675b6c4d_fk_personal_id_personal` (`id_personal`),
  KEY `registros_auditoria_cliente_responsable__bcb4a827_fk_cliente_i` (`cliente_responsable_id`),
  KEY `registros_auditoria_reserva_numero_5a643a85` (`reserva_numero`),
  CONSTRAINT `registros_auditoria_cliente_responsable__bcb4a827_fk_cliente_i` FOREIGN KEY (`cliente_responsable_id`) REFERENCES `cliente` (`id_cliente`),
  CONSTRAINT `registros_auditoria_id_personal_675b6c4d_fk_personal_id_personal` FOREIGN KEY (`id_personal`) REFERENCES `personal` (`id_personal`),
  CONSTRAINT `registros_auditoria_chk_1` CHECK ((`reserva_numero` >= 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `reserva` (
  `id_reserva` int NOT NULL AUTO_INCREMENT,
  `fecha` date NOT NULL,
  `hora` time(6) NOT NULL,
  `estado` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL,
  `id_abono` int DEFAULT NULL,
  `id_cliente` int NOT NULL,
  `id_personal` int NOT NULL,
  `id_personal_servicio` int NOT NULL,
  `modalidad_pago` varchar(10) COLLATE utf8mb4_unicode_ci NOT NULL,
  `precio_acordado` decimal(10,2) DEFAULT NULL,
  `enlace_mercado_pago` varchar(500) COLLATE utf8mb4_unicode_ci NOT NULL,
  `importe_mercado_pago` decimal(10,2) DEFAULT NULL,
  `referencia_mercado_pago` char(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `porcentaje_abono_acordado` smallint unsigned DEFAULT NULL,
  `recordatorio_habilitado` tinyint(1) NOT NULL,
  `vence_confirmacion` datetime(6) DEFAULT NULL,
  PRIMARY KEY (`id_reserva`),
  UNIQUE KEY `id_abono` (`id_abono`),
  UNIQUE KEY `referencia_mercado_pago` (`referencia_mercado_pago`),
  KEY `reserva_id_personal_servicio_cec44f27_fk_servicio_` (`id_personal_servicio`),
  KEY `reserva_id_cliente_54ffb038_fk_cliente_id_cliente` (`id_cliente`),
  KEY `reserva_fecha_hora_idx` (`fecha`,`hora`),
  KEY `reserva_personal_fecha_idx` (`id_personal`,`fecha`,`hora`),
  KEY `reserva_vence_confirmacion_5b28bd77` (`vence_confirmacion`),
  CONSTRAINT `reserva_id_abono_b4628753_fk_pago_abono_id_abono` FOREIGN KEY (`id_abono`) REFERENCES `pago_abono` (`id_abono`),
  CONSTRAINT `reserva_id_cliente_54ffb038_fk_cliente_id_cliente` FOREIGN KEY (`id_cliente`) REFERENCES `cliente` (`id_cliente`),
  CONSTRAINT `reserva_id_personal_fa0ee867_fk_personal_id_personal` FOREIGN KEY (`id_personal`) REFERENCES `personal` (`id_personal`),
  CONSTRAINT `reserva_id_personal_servicio_cec44f27_fk_servicio_` FOREIGN KEY (`id_personal_servicio`) REFERENCES `servicio_personal` (`id_personal_servicio`),
  CONSTRAINT `reserva_chk_1` CHECK ((`porcentaje_abono_acordado` >= 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `reserva_etiquetas` (
  `id` int NOT NULL AUTO_INCREMENT,
  `reserva_id` int NOT NULL,
  `etiqueta_id` int NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `reserva_etiquetas_reserva_id_etiqueta_id_559cbe52_uniq` (`reserva_id`,`etiqueta_id`),
  KEY `reserva_etiquetas_etiqueta_id_42c3adcb_fk_etiqueta_id_etiqueta` (`etiqueta_id`),
  CONSTRAINT `reserva_etiquetas_etiqueta_id_42c3adcb_fk_etiqueta_id_etiqueta` FOREIGN KEY (`etiqueta_id`) REFERENCES `etiqueta` (`id_etiqueta`),
  CONSTRAINT `reserva_etiquetas_reserva_id_f8354fa0_fk_reserva_id_reserva` FOREIGN KEY (`reserva_id`) REFERENCES `reserva` (`id_reserva`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `rol` (
  `id_rol` int NOT NULL AUTO_INCREMENT,
  `nombre_rol` varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL,
  `descripcion` longtext COLLATE utf8mb4_unicode_ci NOT NULL,
  PRIMARY KEY (`id_rol`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `servicio` (
  `id_servicio` int NOT NULL AUTO_INCREMENT,
  `nombre_s` varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL,
  `descripcion` longtext COLLATE utf8mb4_unicode_ci NOT NULL,
  `id_categoria` int DEFAULT NULL,
  PRIMARY KEY (`id_servicio`),
  KEY `servicio_id_categoria_807a0d85_fk_categoria` (`id_categoria`),
  CONSTRAINT `servicio_id_categoria_807a0d85_fk_categoria` FOREIGN KEY (`id_categoria`) REFERENCES `categoria_servicio` (`id_categoria`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `foto_servicio` (
  `servicio_id` int NOT NULL,
  `imagen` longblob NOT NULL,
  PRIMARY KEY (`servicio_id`),
  CONSTRAINT `foto_servicio_servicio_id_c22f42b0_fk_servicio_id_servicio` FOREIGN KEY (`servicio_id`) REFERENCES `servicio` (`id_servicio`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE `servicio_personal` (
  `id_personal_servicio` int NOT NULL AUTO_INCREMENT,
  `duracion_aproximada` int unsigned NOT NULL,
  `precio` decimal(10,2) NOT NULL,
  `id_personal` int NOT NULL,
  `id_servicio` int NOT NULL,
  PRIMARY KEY (`id_personal_servicio`),
  KEY `servicio_personal_id_personal_2b482213_fk_personal_id_personal` (`id_personal`),
  KEY `servicio_personal_id_servicio_445f0f8a_fk_servicio_id_servicio` (`id_servicio`),
  CONSTRAINT `servicio_personal_id_personal_2b482213_fk_personal_id_personal` FOREIGN KEY (`id_personal`) REFERENCES `personal` (`id_personal`),
  CONSTRAINT `servicio_personal_id_servicio_445f0f8a_fk_servicio_id_servicio` FOREIGN KEY (`id_servicio`) REFERENCES `servicio` (`id_servicio`),
  CONSTRAINT `servicio_personal_chk_1` CHECK ((`duracion_aproximada` >= 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Metadatos de arranque de Django obtenidos en la base vacía.
INSERT INTO `auth_group` (`id`, `name`) VALUES
    (1, 'Dueña'),
    (2, 'Desarrolladores'),
    (3, 'Asistentes');

INSERT INTO `django_content_type` (`id`, `app_label`, `model`) VALUES
    (1, 'admin', 'logentry'),
    (2, 'auth', 'permission'),
    (3, 'auth', 'group'),
    (4, 'auth', 'user'),
    (5, 'contenttypes', 'contenttype'),
    (6, 'sessions', 'session'),
    (7, 'agenda', 'cliente'),
    (8, 'agenda', 'oficio'),
    (9, 'agenda', 'pagoabono'),
    (10, 'agenda', 'personal'),
    (11, 'agenda', 'rol'),
    (12, 'agenda', 'servicio'),
    (13, 'agenda', 'oficiopersonal'),
    (14, 'agenda', 'registrosauditoria'),
    (15, 'agenda', 'reserva'),
    (16, 'agenda', 'notificacion'),
    (17, 'agenda', 'serviciopersonal'),
    (18, 'agenda', 'categoriaservicio'),
    (19, 'agenda', 'etiqueta'),
    (20, 'agenda', 'configuracionabono'),
    (21, 'agenda', 'diaagenda'),
    (22, 'agenda', 'bloqueoagenda'),
    (23, 'agenda', 'programacionrespaldo'),
    (24, 'agenda', 'respaldoprogramado'),
    (25, 'agenda', 'pagosaldomercadopago'),
    (26, 'agenda', 'codigoclientesms'),
    (27, 'agenda', 'limitediariosms'),
    (28, 'agenda', 'correoagenda'),
    (29, 'agenda', 'configuracioncorreos'),
    (30, 'axes', 'accessattempt'),
    (31, 'axes', 'accesslog'),
    (32, 'axes', 'accessfailurelog'),
    (33, 'axes', 'accessattemptexpiration'),
    (34, 'agenda', 'fotoservicio'),
    (35, 'agenda', 'confirmacionprofesional'),
    (36, 'agenda', 'lecturanotificaciones');

INSERT INTO `auth_permission` (`id`, `name`, `content_type_id`, `codename`) VALUES
    (1, 'Can add log entry', 1, 'add_logentry'),
    (2, 'Can change log entry', 1, 'change_logentry'),
    (3, 'Can delete log entry', 1, 'delete_logentry'),
    (4, 'Can view log entry', 1, 'view_logentry'),
    (5, 'Can add permission', 2, 'add_permission'),
    (6, 'Can change permission', 2, 'change_permission'),
    (7, 'Can delete permission', 2, 'delete_permission'),
    (8, 'Can view permission', 2, 'view_permission'),
    (9, 'Can add group', 3, 'add_group'),
    (10, 'Can change group', 3, 'change_group'),
    (11, 'Can delete group', 3, 'delete_group'),
    (12, 'Can view group', 3, 'view_group'),
    (13, 'Can add user', 4, 'add_user'),
    (14, 'Can change user', 4, 'change_user'),
    (15, 'Can delete user', 4, 'delete_user'),
    (16, 'Can view user', 4, 'view_user'),
    (17, 'Can add content type', 5, 'add_contenttype'),
    (18, 'Can change content type', 5, 'change_contenttype'),
    (19, 'Can delete content type', 5, 'delete_contenttype'),
    (20, 'Can view content type', 5, 'view_contenttype'),
    (21, 'Can add session', 6, 'add_session'),
    (22, 'Can change session', 6, 'change_session'),
    (23, 'Can delete session', 6, 'delete_session'),
    (24, 'Can view session', 6, 'view_session'),
    (25, 'Can add cliente', 7, 'add_cliente'),
    (26, 'Can change cliente', 7, 'change_cliente'),
    (27, 'Can delete cliente', 7, 'delete_cliente'),
    (28, 'Can view cliente', 7, 'view_cliente'),
    (29, 'Can add oficio', 8, 'add_oficio'),
    (30, 'Can change oficio', 8, 'change_oficio'),
    (31, 'Can delete oficio', 8, 'delete_oficio'),
    (32, 'Can view oficio', 8, 'view_oficio'),
    (33, 'Can add pago abono', 9, 'add_pagoabono'),
    (34, 'Can change pago abono', 9, 'change_pagoabono'),
    (35, 'Can delete pago abono', 9, 'delete_pagoabono'),
    (36, 'Can view pago abono', 9, 'view_pagoabono'),
    (37, 'Can add personal', 10, 'add_personal'),
    (38, 'Can change personal', 10, 'change_personal'),
    (39, 'Can delete personal', 10, 'delete_personal'),
    (40, 'Can view personal', 10, 'view_personal'),
    (41, 'Can add rol', 11, 'add_rol'),
    (42, 'Can change rol', 11, 'change_rol'),
    (43, 'Can delete rol', 11, 'delete_rol'),
    (44, 'Can view rol', 11, 'view_rol'),
    (45, 'Can add servicio', 12, 'add_servicio'),
    (46, 'Can change servicio', 12, 'change_servicio'),
    (47, 'Can delete servicio', 12, 'delete_servicio'),
    (48, 'Can view servicio', 12, 'view_servicio'),
    (49, 'Can add oficio personal', 13, 'add_oficiopersonal'),
    (50, 'Can change oficio personal', 13, 'change_oficiopersonal'),
    (51, 'Can delete oficio personal', 13, 'delete_oficiopersonal'),
    (52, 'Can view oficio personal', 13, 'view_oficiopersonal'),
    (53, 'Can add registros auditoria', 14, 'add_registrosauditoria'),
    (54, 'Can change registros auditoria', 14, 'change_registrosauditoria'),
    (55, 'Can delete registros auditoria', 14, 'delete_registrosauditoria'),
    (56, 'Can view registros auditoria', 14, 'view_registrosauditoria'),
    (57, 'Can add reserva', 15, 'add_reserva'),
    (58, 'Can change reserva', 15, 'change_reserva'),
    (59, 'Can delete reserva', 15, 'delete_reserva'),
    (60, 'Can view reserva', 15, 'view_reserva'),
    (61, 'Can add notificacion', 16, 'add_notificacion'),
    (62, 'Can change notificacion', 16, 'change_notificacion'),
    (63, 'Can delete notificacion', 16, 'delete_notificacion'),
    (64, 'Can view notificacion', 16, 'view_notificacion'),
    (65, 'Can add servicio personal', 17, 'add_serviciopersonal'),
    (66, 'Can change servicio personal', 17, 'change_serviciopersonal'),
    (67, 'Can delete servicio personal', 17, 'delete_serviciopersonal'),
    (68, 'Can view servicio personal', 17, 'view_serviciopersonal'),
    (69, 'Can add categoria servicio', 18, 'add_categoriaservicio'),
    (70, 'Can change categoria servicio', 18, 'change_categoriaservicio'),
    (71, 'Can delete categoria servicio', 18, 'delete_categoriaservicio'),
    (72, 'Can view categoria servicio', 18, 'view_categoriaservicio'),
    (73, 'Can add etiqueta', 19, 'add_etiqueta'),
    (74, 'Can change etiqueta', 19, 'change_etiqueta'),
    (75, 'Can delete etiqueta', 19, 'delete_etiqueta'),
    (76, 'Can view etiqueta', 19, 'view_etiqueta'),
    (77, 'Can add configuracion abono', 20, 'add_configuracionabono'),
    (78, 'Can change configuracion abono', 20, 'change_configuracionabono'),
    (79, 'Can delete configuracion abono', 20, 'delete_configuracionabono'),
    (80, 'Can view configuracion abono', 20, 'view_configuracionabono'),
    (81, 'Can add dia agenda', 21, 'add_diaagenda'),
    (82, 'Can change dia agenda', 21, 'change_diaagenda'),
    (83, 'Can delete dia agenda', 21, 'delete_diaagenda'),
    (84, 'Can view dia agenda', 21, 'view_diaagenda'),
    (85, 'Can add bloqueo agenda', 22, 'add_bloqueoagenda'),
    (86, 'Can change bloqueo agenda', 22, 'change_bloqueoagenda'),
    (87, 'Can delete bloqueo agenda', 22, 'delete_bloqueoagenda'),
    (88, 'Can view bloqueo agenda', 22, 'view_bloqueoagenda'),
    (89, 'Can add programacion respaldo', 23, 'add_programacionrespaldo'),
    (90, 'Can change programacion respaldo', 23, 'change_programacionrespaldo'),
    (91, 'Can delete programacion respaldo', 23, 'delete_programacionrespaldo'),
    (92, 'Can view programacion respaldo', 23, 'view_programacionrespaldo'),
    (93, 'Can add respaldo programado', 24, 'add_respaldoprogramado'),
    (94, 'Can change respaldo programado', 24, 'change_respaldoprogramado'),
    (95, 'Can delete respaldo programado', 24, 'delete_respaldoprogramado'),
    (96, 'Can view respaldo programado', 24, 'view_respaldoprogramado'),
    (97, 'Can add pago saldo mercado pago', 25, 'add_pagosaldomercadopago'),
    (98, 'Can change pago saldo mercado pago', 25, 'change_pagosaldomercadopago'),
    (99, 'Can delete pago saldo mercado pago', 25, 'delete_pagosaldomercadopago'),
    (100, 'Can view pago saldo mercado pago', 25, 'view_pagosaldomercadopago'),
    (101, 'Can add codigo cliente sms', 26, 'add_codigoclientesms'),
    (102, 'Can change codigo cliente sms', 26, 'change_codigoclientesms'),
    (103, 'Can delete codigo cliente sms', 26, 'delete_codigoclientesms'),
    (104, 'Can view codigo cliente sms', 26, 'view_codigoclientesms'),
    (105, 'Can add limite diario sms', 27, 'add_limitediariosms'),
    (106, 'Can change limite diario sms', 27, 'change_limitediariosms'),
    (107, 'Can delete limite diario sms', 27, 'delete_limitediariosms'),
    (108, 'Can view limite diario sms', 27, 'view_limitediariosms'),
    (109, 'Can add correo agenda', 28, 'add_correoagenda'),
    (110, 'Can change correo agenda', 28, 'change_correoagenda'),
    (111, 'Can delete correo agenda', 28, 'delete_correoagenda'),
    (112, 'Can view correo agenda', 28, 'view_correoagenda'),
    (113, 'Can add configuracion correos', 29, 'add_configuracioncorreos'),
    (114, 'Can change configuracion correos', 29, 'change_configuracioncorreos'),
    (115, 'Can delete configuracion correos', 29, 'delete_configuracioncorreos'),
    (116, 'Can view configuracion correos', 29, 'view_configuracioncorreos'),
    (117, 'Can add access attempt', 30, 'add_accessattempt'),
    (118, 'Can change access attempt', 30, 'change_accessattempt'),
    (119, 'Can delete access attempt', 30, 'delete_accessattempt'),
    (120, 'Can view access attempt', 30, 'view_accessattempt'),
    (121, 'Can add access log', 31, 'add_accesslog'),
    (122, 'Can change access log', 31, 'change_accesslog'),
    (123, 'Can delete access log', 31, 'delete_accesslog'),
    (124, 'Can view access log', 31, 'view_accesslog'),
    (125, 'Can add access failure', 32, 'add_accessfailurelog'),
    (126, 'Can change access failure', 32, 'change_accessfailurelog'),
    (127, 'Can delete access failure', 32, 'delete_accessfailurelog'),
    (128, 'Can view access failure', 32, 'view_accessfailurelog'),
    (129, 'Can add access attempt expiration', 33, 'add_accessattemptexpiration'),
    (130, 'Can change access attempt expiration', 33, 'change_accessattemptexpiration'),
    (131, 'Can delete access attempt expiration', 33, 'delete_accessattemptexpiration'),
    (132, 'Can view access attempt expiration', 33, 'view_accessattemptexpiration'),
    (133, 'Can add foto servicio', 34, 'add_fotoservicio'),
    (134, 'Can change foto servicio', 34, 'change_fotoservicio'),
    (135, 'Can delete foto servicio', 34, 'delete_fotoservicio'),
    (136, 'Can view foto servicio', 34, 'view_fotoservicio'),
    (137, 'Can add confirmacion profesional', 35, 'add_confirmacionprofesional'),
    (138, 'Can change confirmacion profesional', 35, 'change_confirmacionprofesional'),
    (139, 'Can delete confirmacion profesional', 35, 'delete_confirmacionprofesional'),
    (140, 'Can view confirmacion profesional', 35, 'view_confirmacionprofesional'),
    (141, 'Can add lectura notificaciones', 36, 'add_lecturanotificaciones'),
    (142, 'Can change lectura notificaciones', 36, 'change_lecturanotificaciones'),
    (143, 'Can delete lectura notificaciones', 36, 'delete_lecturanotificaciones'),
    (144, 'Can view lectura notificaciones', 36, 'view_lecturanotificaciones');

INSERT INTO `django_migrations` (`id`, `app`, `name`, `applied`) VALUES
    (1, 'contenttypes', '0001_initial', '2026-12-06 21:56:26.145034'),
    (2, 'auth', '0001_initial', '2026-12-06 21:56:26.473743'),
    (3, 'admin', '0001_initial', '2026-12-06 21:56:26.568409'),
    (4, 'admin', '0002_logentry_remove_auto_add', '2026-12-06 21:56:26.577997'),
    (5, 'admin', '0003_logentry_add_action_flag_choices', '2026-12-06 21:56:26.586558'),
    (6, 'contenttypes', '0002_remove_content_type_name', '2026-12-06 21:56:26.655608'),
    (7, 'auth', '0002_alter_permission_name_max_length', '2026-12-06 21:56:26.696203'),
    (8, 'auth', '0003_alter_user_email_max_length', '2026-12-06 21:56:26.730477'),
    (9, 'auth', '0004_alter_user_username_opts', '2026-12-06 21:56:26.737675'),
    (10, 'auth', '0005_alter_user_last_login_null', '2026-12-06 21:56:26.773570'),
    (11, 'auth', '0006_require_contenttypes_0002', '2026-12-06 21:56:26.775075'),
    (12, 'auth', '0007_alter_validators_add_error_messages', '2026-12-06 21:56:26.783124'),
    (13, 'auth', '0008_alter_user_username_max_length', '2026-12-06 21:56:26.824275'),
    (14, 'auth', '0009_alter_user_last_name_max_length', '2026-12-06 21:56:26.866041'),
    (15, 'auth', '0010_alter_group_name_max_length', '2026-12-06 21:56:26.885324'),
    (16, 'auth', '0011_update_proxy_permissions', '2026-12-06 21:56:26.895403'),
    (17, 'auth', '0012_alter_user_first_name_max_length', '2026-12-06 21:56:26.936061'),
    (18, 'agenda', '0001_initial', '2026-12-06 21:56:27.483648'),
    (19, 'agenda', '0002_categoriaservicio_etiqueta_servicio_categoria_and_more', '2026-12-06 21:56:27.644923'),
    (20, 'agenda', '0003_cliente_usuario', '2026-12-06 21:56:27.695331'),
    (21, 'agenda', '0004_alter_serviciopersonal_id_servicio', '2026-12-06 21:56:27.712063'),
    (22, 'agenda', '0005_alter_registrosauditoria_options_personal_usuario', '2026-12-06 21:56:27.779403'),
    (23, 'agenda', '0006_personal_password', '2026-12-06 21:56:27.823691'),
    (24, 'agenda', '0007_registrosauditoria_personal_nullable', '2026-12-06 21:56:27.874030'),
    (25, 'agenda', '0008_remove_personal_password', '2026-12-06 21:56:27.921015'),
    (26, 'agenda', '0009_opciones_pago_reserva', '2026-12-06 21:56:28.024085'),
    (27, 'agenda', '0010_verificacion_mercado_pago', '2026-12-06 21:56:28.195574'),
    (28, 'agenda', '0011_marcar_pagos_simulados', '2026-12-06 21:56:28.232013'),
    (29, 'agenda', '0012_registrar_pago_saldo', '2026-12-06 21:56:28.278758'),
    (30, 'agenda', '0013_contacto_cliente_unico', '2026-12-06 21:56:28.377718'),
    (31, 'agenda', '0014_indices_agenda_reservas', '2026-12-06 21:56:28.472130'),
    (32, 'agenda', '0015_porcentaje_abono_configurable', '2026-12-06 21:56:28.561769'),
    (33, 'agenda', '0016_gestionar_tabla_auditoria', '2026-12-06 21:56:28.588252'),
    (34, 'agenda', '0017_bloqueos_agenda', '2026-12-06 21:56:28.650788'),
    (35, 'agenda', '0018_respaldos_programados', '2026-12-06 21:56:28.678909'),
    (36, 'agenda', '0019_pago_saldo_mercado_pago', '2026-12-06 21:56:28.744916'),
    (37, 'agenda', '0020_acceso_clientes_sms', '2026-12-06 21:56:28.789361'),
    (38, 'agenda', '0021_roles_y_disponibilidad', '2026-12-06 21:56:28.866218'),
    (39, 'agenda', '0022_correos_agenda', '2026-12-06 21:56:29.031570'),
    (40, 'agenda', '0023_gmail_y_configuracion_correos', '2026-12-06 21:56:29.371934'),
    (41, 'agenda', '0024_unidad_recordatorio', '2026-12-06 21:56:29.496264'),
    (42, 'agenda', '0025_auditoria_reservas', '2026-12-06 21:56:29.704892'),
    (43, 'axes', '0001_initial', '2026-12-06 21:56:29.738896'),
    (44, 'axes', '0002_auto_20151217_2044', '2026-12-06 21:56:29.901636'),
    (45, 'axes', '0003_auto_20160322_0929', '2026-12-06 21:56:29.918039'),
    (46, 'axes', '0004_auto_20181024_1538', '2026-12-06 21:56:29.932680'),
    (47, 'axes', '0005_remove_accessattempt_trusted', '2026-12-06 21:56:29.968305'),
    (48, 'axes', '0006_remove_accesslog_trusted', '2026-12-06 21:56:29.996773'),
    (49, 'axes', '0007_alter_accessattempt_unique_together', '2026-12-06 21:56:30.034877'),
    (50, 'axes', '0008_accessfailurelog', '2026-12-06 21:56:30.090880'),
    (51, 'axes', '0009_add_session_hash', '2026-12-06 21:56:30.122548'),
    (52, 'axes', '0010_accessattemptexpiration', '2026-12-06 21:56:30.166418'),
    (53, 'sessions', '0001_initial', '2026-12-06 21:56:30.190189'),
    (54, 'agenda', '0026_foto_servicio', UTC_TIMESTAMP(6)),
    (55, 'agenda', '0027_fotos_catalogo', UTC_TIMESTAMP(6)),
    (56, 'agenda', '0028_confirmacion_profesional', UTC_TIMESTAMP(6)),
    (57, 'agenda', '0029_vencimiento_confirmacion', UTC_TIMESTAMP(6)),
    (58, 'agenda', '0030_lectura_notificaciones', UTC_TIMESTAMP(6));

SET SESSION FOREIGN_KEY_CHECKS = @RG_BEAUTY_FK_ANTERIOR;
