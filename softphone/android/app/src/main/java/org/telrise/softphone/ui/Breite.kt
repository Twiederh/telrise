package org.telrise.softphone.ui

import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.coerceAtLeast
import androidx.compose.ui.unit.dp

/** Platz für die Tabs am linken Rand (Tablet, Handy im Querformat, breites geteiltes Fenster) */
@Composable
fun breit(): Boolean = LocalConfiguration.current.screenWidthDp >= 600

/** Platz für Liste und Unterhaltung nebeneinander */
@Composable
fun zweispaltig(): Boolean = LocalConfiguration.current.screenWidthDp >= 720

/** Tablet, unabhängig davon, wie es gehalten wird */
@Composable
fun tablet(): Boolean = LocalConfiguration.current.smallestScreenWidthDp >= 600

/** Höchste Höhe eines Videobilds: am Tablet gut die halbe Fensterhöhe, sonst wie bisher */
@Composable
fun bildHoehe(): Dp =
    if (tablet()) (LocalConfiguration.current.screenHeightDp * 0.55f).dp.coerceAtLeast(360.dp) else 360.dp

/** Höchste Breite von Listen, damit Name und Knöpfe beieinander bleiben */
val LISTE_BREITE = 840.dp
